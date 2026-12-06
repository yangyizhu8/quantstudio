# -*- coding: utf-8 -*-
"""R4 批自检：只读核对，只写 SELF-CHECK-R4.json。

核什么：
  A 冻结与原件：P3 冻结锚 106 件；R2 的 8 项、R3 的 5 项交付与登记件逐项未变；
  B P3 v3 改动面：差异件与「由两份原文重新生成的差异」逐字节相同，v2 被换掉的行恰为预期的 10 行；分类 37 / 2 / 3 不变；
  C 修前基线：42 例逐例映射的读数断言全过，且与 v3 §3 的四个分组逐例一致；对照例 D1-07、D3-04 修前实测绿；
  D J3 v5 对照读数：非交互例外只属于 import --dry-run；安装、更新·修复、恢复的备份与回滚逐种与读数相符；
  E P4 v5 对照读数：版本拒绝早退、未检查读数 null、取消的内核返回值；DELIVERABLES-R3.json 的引用链；
  F 引用完整：三份文档引用路径无悬空、代码围栏成对、无替换字符；
  G 零写入旁证：quantstudio/ 与 webapp/ 自本轮开始以来零改动；tests/、scripts/、config/ 的改动逐个列明，须能按路径归到其他线。

用法（仓库根）：python docs/evidence/web-agent/n23-review-fix-20261125/selfcheck_r4.py
退出码：0=A–G 全过；1=有不符项。
"""
from __future__ import annotations

import difflib
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

from selfcheck import PATH_RE, PLANNED, RUNTIME_DIRS, sha

ROOT = Path(__file__).resolve().parents[4]
HERE = Path(__file__).resolve().parent
ADM = ROOT / "docs/evidence/web-agent/node23-admission-20261124"
SHADOW = ROOT / ".dispatcher-federation/handoff/dispatch-shadow/20261120"
PR = HERE / "probe-r4"
P3V2, P3V3, DIFF = HERE / "P3-FIX-PLAN-v2.md", HERE / "P3-FIX-PLAN-v3.md", HERE / "P3-FIX-PLAN-v2-to-v3.diff"
DOCS = {"P3": P3V3, "J3": HERE / "J3-DESIGN-v5.md", "P4": HERE / "P4-PREFLIGHT-v5.md"}
RD, SC, BASE = PR / "probe-readings.json", PR / "probe_r4.py", PR / "P3-PRE-FIX-BASELINE.json"
BLOCK = "5d4c1dcd609c58e7"
ROUND_START = time.mktime(time.strptime("2026-11-26 00:15:00", "%Y-%m-%d %H:%M:%S"))   # R3 交付（00:13）之后
TEXT = {k: p.read_text(encoding="utf-8") for k, p in DOCS.items()}
LINES = {k: v.split("\n") for k, v in TEXT.items()}
P = json.loads(RD.read_text(encoding="utf-8"))["probes"]


def between(key, start, end):
    """取 start 所在行到 end 所在行之前的一段文本。"""
    lines = LINES[key]
    i = next(n for n, line in enumerate(lines) if line.startswith(start))
    j = next(n for n, line in enumerate(lines) if n > i and line.startswith(end))
    return "\n".join(lines[i:j])


def expand(text):
    """把「D1-01～D1-07、D2-01」这样的写法展开成用例号列表。"""
    out = []
    for tok in re.findall(r"D\d-\d\d(?:～D\d-\d\d)?", text):
        if "～" in tok:
            a, b = tok.split("～")
            out += [f"{a[:2]}-{n:02d}" for n in range(int(a[3:]), int(b[3:]) + 1)]
        else:
            out.append(tok)
    return sorted(set(out))


def changed_since(top: Path, since: float):
    """top 之下 since 之后改动过的文件；跳过依赖目录、缓存与构建产物。"""
    hits = []
    for dirpath, dirnames, filenames in os.walk(top):
        dirnames[:] = [d for d in dirnames if d not in ("node_modules", "__pycache__", ".git", "dist", ".pytest_cache", ".venv")]
        for f in filenames:
            p = Path(dirpath) / f
            try:
                if p.stat().st_mtime > since:
                    hits.append(p.relative_to(ROOT).as_posix())
            except OSError:
                pass
    return sorted(hits)


def main() -> int:
    out = {"tool": "n23-review-fix selfcheck R4", "block_id": BLOCK,
           "observed_at": datetime.now().astimezone().isoformat(timespec="seconds")}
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
    r3 = json.loads((HERE / "DELIVERABLES-R3.json").read_text(encoding="utf-8"))
    listed = [{"batch": "R2", "file": r["path"], "expected": r["sha256"], "actual": sha(ROOT / r["path"])} for r in r2["items"]]
    listed += [{"batch": "R3", "file": r["path"], "expected": r["sha256"], "actual": sha(ROOT / r["path"])} for r in r3["items"]]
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
            not anchor_bad and all(r["actual"] == r["expected"] for r in listed + fixed_rows)
            and len(r2["items"]) == 8 and len(r3["items"]) == 5,
            anchor_files=len(manifest), anchor_mismatched=anchor_bad, listed_deliverables=listed, fixed_items=fixed_rows)

    # ---- B
    v2, v3 = P3V2.read_text(encoding="utf-8"), TEXT["P3"]
    regen = ("\n".join(difflib.unified_diff(v2.split("\n"), v3.split("\n"), fromfile="a/P3-FIX-PLAN-v2.md",
                                           tofile="b/P3-FIX-PLAN-v3.md", n=0, lineterm="")) + "\n").encode("utf-8")
    v2_lines, v3_set = [x for x in v2.split("\n") if x.strip()], set(v3.split("\n"))
    removed = [x for x in v2_lines if x not in v3_set]
    expected_removed = ["**Date**: 2026-11-26（v2）", "**版本**: **v2（2026-11-26", "**修前预期更正清单**（复核 v1 时逐例对码发现；",
                        "- 修前一栏来自读码推断，未经执行。", "| D2-02 | 缺陷复现 |", "| D2-03 | 缺陷复现 |", "| D2-09 | 缺陷复现 |",
                        "| D3-02 | 缺陷复现 |", "| D3-04 | 正向对照 |", "2. 新增 `tests/test_web_deploy_ptrade_fix.py`："]
    removed_ok = len(removed) == len(expected_removed) and all(
        sum(line.startswith(p) for line in removed) == 1 for p in expected_removed)
    added = [{"line": n + 1, "head": line[:46]} for n, line in enumerate(LINES["P3"]) if line.strip() and line not in set(v2_lines)]
    rows = re.findall(r"^\| (D\d-\d\d) \| (缺陷复现|正向对照|回归) \|", TEXT["P3"], re.M)
    ids = [r[0] for r in rows]
    expected_ids = ([f"D1-{n:02d}" for n in range(1, 8)] + [f"D2-{n:02d}" for n in range(1, 10)]
                    + [f"D3-{n:02d}" for n in range(1, 7)] + [f"D4-{n:02d}" for n in range(1, 7)]
                    + [f"D5-{n:02d}" for n in range(1, 10)] + [f"D6-{n:02d}" for n in range(1, 6)])
    by = {c: sorted(i for i, k in rows if k == c) for c in ("缺陷复现", "正向对照", "回归")}
    must = ["现行不分阶段，走 D2-01 同一流程", "同 D2-02；没有「仅备份、目标未动」的说明", "三种受控先后", "三处一致",
            "原始名目录不存在，子进程无从备份", "夹具约束见表下", "D3-04 的夹具约束（v3 增补）", "完整实测 28 例", "部分实测 3 例",
            "等同计入 2 例", "未实测 9 例", "实测不替代实施验收", "## 0C 逐项修改对照（v2 → v3", BLOCK, "supplement:23:7f78ffde73fb491e"]
    d107 = next(line for line in LINES["P3"] if re.match(r"^\| D1-07 \| (缺陷复现|正向对照|回归) \|", line))
    d304 = next(line for line in LINES["P3"] if re.match(r"^\| D3-04 \| (缺陷复现|正向对照|回归) \|", line))
    section("B_p3_v3_change_scope",
            sha(P3V2) == "6b423602f861d26830f3b1ceb2b5392e6a61e063a1b7750157c8a9a869f35a1d"
            and sha(P3V3) == "ad70bebceb6f7d21563f7e0d053f1fd7678d1612f52fbe396ca3ada5c77213c2"
            and regen == DIFF.read_bytes() and removed_ok
            and sorted(ids) == sorted(expected_ids) and len(ids) == len(set(ids)) == 42
            and by["正向对照"] == ["D1-07", "D3-04"] and by["回归"] == ["D4-03", "D4-04", "D5-03"] and len(by["缺陷复现"]) == 37
            and "正向对照" in d107 and "正向对照" in d304
            and all(x in TEXT["P3"] for x in must)
            and "每个用例在修复前必须" not in TEXT["P3"] and "修前一栏来自读码推断，未经执行。实施时" not in TEXT["P3"],
            v2_sha256=sha(P3V2), v3_sha256=sha(P3V3), v3_bytes=P3V3.stat().st_size,
            diff_sha256=sha(DIFF), diff_bytes=DIFF.stat().st_size, diff_regenerated_equal=regen == DIFF.read_bytes(),
            v2_lines_total=len(v2_lines), v2_lines_kept=len(v2_lines) - len(removed), v2_lines_removed=[r[:40] for r in removed],
            removed_as_expected=removed_ok, added_line_count=len(added), added_lines=added, counts={k: len(v) for k, v in by.items()},
            control_rows=[d107, d304])

    # ---- C
    base = json.loads(BASE.read_text(encoding="utf-8"))
    src_ok = all(sha(ROOT / v["path"]) == v["sha256"] for v in base["sources"].values())
    cases = base["cases"]
    st = {c["case"]: c["status"] for c in cases}
    groups = {"measured": "**完整实测 28 例**", "partial": "**部分实测 3 例**", "equivalent": "**等同计入 2 例**",
              "not_measured": "**未实测 9 例**"}
    sec = TEXT["P3"][TEXT["P3"].index("**修前一栏的实测状态（v3）**"):TEXT["P3"].index("- 实测不替代实施验收")]
    doc_map = {}
    for s, head in groups.items():
        seg = sec[sec.index(head):]
        seg = seg[:seg.index("\n  - ") if "\n  - " in seg else len(seg)]
        seg = seg[:seg.index("\n- ")] if "\n- " in seg else seg
        doc_map[s] = expand(seg)
    base_map = {s: sorted(c["case"] for c in cases if c["status"] == s) for s in groups}
    K = "P3.manager.D2-01_D2-09_cancel_distribution"
    KI, KD, KR = "P3.manager.D2-09_controlled_interleave", "P3.manager.D3-03_D3-04_D3-05_target_key", "P3.manager.D1-07_restart_adopts_complete_manifest"
    key_reads = {  # 不经基线文件，直接从读数复核对照例与 D2-09
        "D1-07_child_rc": P["P3.child.D1-07_complete"]["rc"] == 0 and P["P3.child.D1-07_complete"]["state"] == "done",
        "D1-07_after_restart_state": P[KR]["after_restart"]["state"] == "done",
        "D3-04_diff_targets": P[KD]["D3-04_diff_targets"] == ["created", "created"],
        "D3-04_names_and_sha_differ": P[KD]["derived_name"]["c"] == "alpha" and P[KD]["derived_name"]["e"] == "beta"
        and P[KD]["sha12"]["c"] != P[KD]["sha12"]["e"],
        "D3-04_identical_content_second_is_409": P[KD]["diff_targets_but_identical_content"] == ["created", "CONFLICT/409"],
        "D5-03_regression_422": P["P3.api.D5-01_to_D5-04_keep_versions_and_extra_fields"]["D5-03_keep_true"] == [422, "VALIDATION"],
        "D2-09_orderA_settled_err_15of15": P[K]["settled_distribution_n15"] == {"err|DEPLOY_FAILED|manual=no": 15},
        "D2-09_orderC_disk_unconfirmed_memory_err": P[KI]["job_json_on_disk"]["state"] == "unconfirmed"
        and P[KI]["same_manager_get"]["state"] == "err",
    }
    section("C_pre_fix_baseline",
            src_ok and base["block_id"] == BLOCK and len(cases) == 42 and sorted(st) == sorted(expected_ids)
            and base["counts"]["by_status"] == {"measured": 28, "partial": 3, "equivalent": 2, "not_measured": 9}
            and base["counts"]["by_class"] == {"缺陷复现": 37, "正向对照": 2, "回归": 3}
            and all(c["checks"] and all(x["pass"] for x in c["checks"]) for c in cases if c["status"] == "measured")
            and all(k in P for c in cases for k in c["probe_keys"])
            and doc_map == base_map
            and st["D1-07"] == st["D3-04"] == "measured" and st["D5-03"] == "measured"
            and st["D4-03"] == st["D4-04"] == "not_measured"
            and all(key_reads.values())
            and len(P) == 45 and not [k for k, v in P.items() if v.get("_probe") != "ok"],
            baseline_sha256=sha(BASE), baseline_bytes=BASE.stat().st_size, sources_match=src_ok,
            counts=base["counts"], assertions_checked=sum(len(c["checks"]) for c in cases),
            doc_groups={k: len(v) for k, v in doc_map.items()}, groups_match_doc=doc_map == base_map,
            key_readings=key_reads, audit=base["audit"])

    # ---- D
    s23, s29, t = between("J3", "### 2.3 ", "### 2.4 "), between("J3", "### 2.9 ", "## 3 "), TEXT["J3"]
    matrix_forms = ["`import`（实跑）", "`import --dry-run`（L1 演练）", "`import --dry-run --yes`", "`import --yes`",
                    "`recover --action continue` / `rollback`"]
    kinds = ["演练 `import --dry-run`", "安装 install", "更新 update", "修复 repair", "实跑任意模式：备份阶段失败",
             "实跑任意模式：复验异常", "实跑任意模式：进程被杀", "`recover --action rollback`",
             "`recover --action continue`", "`recover`（无残留 journal）"]
    texts = ["实跑 import 的警示段", "演练的提示", "recover continue 的警示段", "recover rollback 的警示段"]
    j = {k: P["J3." + k] for k in ("dry_run_side_effects", "install_with_existing_aux_success", "install_with_existing_aux_then_rollback",
                                   "update_success", "update_overwrite_fail_rollback", "backup_stage_failure", "recover_no_journal",
                                   "repair_mode", "crash_then_recover_continue", "crash_then_recover_continue_overwrite_fail")}
    after_names = lambda probe: {e.replace("\\", "/").rsplit("/", 1)[-1] for e in probe["after"]["entries"]}
    j_checks = {  # 文档 §2.3 / §2.9 的陈述 → 读数
        "§2.3 例外只属于 import --dry-run": "例外只属于 `import --dry-run`" in s23,
        "§2.3 recover 没有演练形态，故无例外": "没有演练形态，故无例外" in s23 and "`recover --action rollback` → exit 2 且 `recover_journal` 零调用" in t,
        "§2.9 演练：回收陈锁 1 次、探测临时文件 1 次、不建 journal 与备份": j["dry_run_side_effects"]["calls"] == {"heals_stale_lock": 1, "probe_dir_writable": 1}
        and j["dry_run_side_effects"]["exit_code"] == 0 and not j["dry_run_side_effects"]["after"]["journal_present"]
        and j["dry_run_side_effects"]["after"]["backup_dirs"] == [],
        "§2.9 安装：不备份，三件登记为本次创建": j["install_with_existing_aux_success"]["backup_dir"] is None
        and j["install_with_existing_aux_success"]["backup_method"] == "none"
        and all(f["action"] == "created" for f in j["install_with_existing_aux_success"]["files"]),
        "REG-J3-03 安装回滚会删掉数据根下原有的同名文件": j["install_with_existing_aux_then_rollback"]["exit_code"] == 9
        and j["install_with_existing_aux_then_rollback"]["rollback_ok"] is True
        and "qfq_aux.db" not in after_names(j["install_with_existing_aux_then_rollback"])
        and j["install_with_existing_aux_then_rollback"]["before"]["aux_rows"] == 7,
        "§2.9 更新：已存在的文件移入备份目录": j["update_success"]["backup_method"] == "rename"
        and {"RESTORE_README.txt", "qfq_aux.db", "quantstudio.db"} == set(j["update_success"]["backup_entries"]),
        "§2.9 覆盖失败回滚＝把备份移回原位": j["update_overwrite_fail_rollback"]["exit_code"] == 9
        and j["update_overwrite_fail_rollback"]["rollback_ok"] is True
        and j["update_overwrite_fail_rollback"]["main_restored"] and j["update_overwrite_fail_rollback"]["aux_restored"],
        "§2.9 备份阶段失败：异常上抛、不回滚、journal 残留、下次导入 exit 7、须先 recover":
        j["backup_stage_failure"]["raised"].startswith("OSError")
        and j["backup_stage_failure"]["after_failure"]["journal_phase"] == "backup_started"
        and j["backup_stage_failure"]["replace_calls"]["overwrite"] == 0
        and j["backup_stage_failure"]["next_import"]["exit_code"] == 7
        and j["backup_stage_failure"]["recover_rollback"]["exit_code"] == 0,
        "§2.9 recover 无残留 journal ⇒ exit 7": j["recover_no_journal"]["exit_code"] == 7,
        "§2.9 修复：备份同更新、留取证摘要；--no-repair ⇒ exit 5": j["repair_mode"]["repair"]["exit_code"] == 0
        and j["repair_mode"]["repair"]["mode"] == "repair" and j["repair_mode"]["repair"]["forensic"] is not None
        and j["repair_mode"]["repair"]["backup_method"] == "rename"
        and j["repair_mode"]["no_repair"]["exit_code"] == 5 and j["repair_mode"]["no_repair"]["failure_kind"] == "3_config",
        "§2.9 进程被杀后由 recover 续做": j["crash_then_recover_continue"]["returncode"] == 9
        and j["crash_then_recover_continue"]["after_crash"]["journal_phase"] == "overwrite_started"
        and j["crash_then_recover_continue"]["recover_continue"]["exit_code"] == 0
        and not j["crash_then_recover_continue"]["after_recover"]["journal_present"],
        "REG-J3-04 续做的替换失败不包裹回滚，journal 仍在；随后 rollback 可还原两库":
        j["crash_then_recover_continue_overwrite_fail"]["raised"].startswith("OSError")
        and j["crash_then_recover_continue_overwrite_fail"]["after_failed_continue"]["journal_present"] is True
        and j["crash_then_recover_continue_overwrite_fail"]["then_rollback"]["exit_code"] == 0
        and sorted(j["crash_then_recover_continue_overwrite_fail"]["then_rollback"]["restored_files"]) == ["qfq_aux.db", "quantstudio.db"],
    }
    stale = [{"line": n + 1, "head": line[:60]} for n, line in enumerate(LINES["J3"])
             if "未复现" in line or "未经运行复现" in line]
    section("D_j3_vs_readings",
            all(x in s23 for x in matrix_forms) and all(x in s29 for x in kinds) and all(x in s29 for x in texts)
            and all(f"| C{n} |" in t for n in (21, 22, 23)) and "| F19 |" in t and "| F20 |" in t
            and all(f"REG-J3-0{n}" in t for n in (3, 4, 5)) and "非 TTY 的 import / recover 恒失败" not in t
            and all(j_checks.values()),
            j3_sha256=sha(DOCS["J3"]), j3_bytes=DOCS["J3"].stat().st_size, statements=j_checks,
            matrix_forms=matrix_forms, run_forms=kinds, texts=texts,
            not_measured_branches=["回滚失败 exit 10", "复验异常仍判成功 exit 0", "取锁之前的各拒绝码（仅 no-repair 的 exit 5 已测）"],
            stale_labels_in_v5=stale)

    # ---- E
    s33 = between("P4", "### 3.3 ", "### 3.4 ")
    ex1 = s33[s33.index("**例一"):s33.index("**内核检查点与到达判据**")]
    k7 = between("P4", "**前端义务（K7", "## 4 文件白名单")
    order = {}
    for m in re.finditer(r"^\| (\d) \| .*? \| `(running|not_checked|malformed|cancelled|passed|failed)` \|", k7, re.M):
        order.setdefault(m.group(2), int(m.group(1)))
    t4 = TEXT["P4"]
    vn, vo, cf, fm1, fm2 = (P["P4." + k] for k in ("version_too_new", "version_too_old", "cancel", "first_file_missing", "second_file_missing"))
    mi, lf, okp = P["P4.manifest_invalid_json"], P["P4.locate_failed"], P["P4.ok_path"]
    r3_p4 = next(r for r in r3["items"] if r["file"] == "P4-PREFLIGHT-v5.md")
    t15 = next((line for line in LINES["P4"] if line.startswith("| T15 |")), "")
    i15 = next((n for n, line in enumerate(LINES["P4"]) if line.startswith("| T15 |")), None)
    hdr = next((LINES["P4"][n] for n in range(i15, -1, -1) if LINES["P4"][n].startswith("| # |")), "")   # T15 所在表的表头
    cells = lambda row: row.rstrip().rstrip("|").count("|") if row else 0
    known_nits = [{"what": "T15 行比表头多一个单元格（排版笔误，内容不受影响）", "t15_line": (i15 + 1) if i15 is not None else None,
                   "t15_cells": cells(t15), "header_cells": cells(hdr), "header": hdr}]
    e_checks = {  # 文档 §3.3 / §3.5 的陈述 → 内核实测读数
        "版本过新 ⇒ exit 6、4_manifest_version": vn["exit_code"] == 6 and vn["failure_kind"] == "4_manifest_version",
        "版本过新 ⇒ manifest_schema_version 为 null": vn["manifest_schema_version"] is None and vn["read_manifest"]["doc_is_none"] is True,
        "版本过新 ⇒ files_checked=0、未到逐文件校验": vn["files_checked"] == 0,
        "版本过新 ⇒ ① 已执行（package_dir 已定位）": vn["package_dir_set"] is True,
        "版本过新 ⇒ message 含「更新程序」": "更新程序" in vn["message"],
        "版本过旧 ⇒ exit 6、2_program_version": vo["exit_code"] == 6 and vo["failure_kind"] == "2_program_version" and vo["manifest_schema_version"] is None,
        "manifest 非法 / 找不到包 ⇒ 1_package、exit 4": mi["exit_code"] == 4 and mi["failure_kind"] == "1_package"
        and lf["exit_code"] == 4 and lf["failure_kind"] == "1_package" and lf["package_dir_set"] is False,
        "首个文件缺失：schema 版本可读为 1 而 files_checked=0（第 ② 步过、第 ③ 步首件即停）":
        fm1["manifest_schema_version"] == 1 and fm1["files_checked"] == 0,
        "第二个文件缺失 ⇒ files_checked=1": fm2["files_checked"] == 1,
        "取消 ⇒ 内核 failure_kind=1_package、原因「校验被取消，未完成全量校验」": cf["exit_code"] == 4
        and cf["failure_kind"] == "1_package" and cf["reasons"] == ["校验被取消，未完成全量校验"],
        "取消的内核原因文本与 §3.5 所引逐字相同": "校验被取消，未完成全量校验" in t4,
        "通过路径 ⇒ exit 0、files_checked=3、schema 版本 1": okp["exit_code"] == 0 and okp["files_checked"] == 3 and okp["manifest_schema_version"] == 1,
    }
    section("E_p4_vs_readings",
            all(x in ex1 for x in ('"manifest_schema_version": null', '"self_check": null', '"db_readings": null',
                                   '"checks_executed": ["locate_package", "manifest_version"]',
                                   '"checks_not_run": ["files", "schema_status", "generation_route", "table_stats"]'))
            and "zero_leak" not in ex1 and '"select1"' not in ex1 and "true" not in ex1
            and all(f"{c} `" in s33 for c in "①②③④⑤⑥")
            and order.get("cancelled", 99) < order.get("failed", 0) and order.get("malformed", 99) < order.get("cancelled", 99)
            and len(order) == 6
            and all(f"| {n} |" in t4 for n in ("T3", "T11", "T15", "T25"))
            and "cancelled 分支位于通用失败分支之前" in t4 and "页面显示「已取消」而不是「不合格」" in t4
            and all(e_checks.values()) and r3_p4["sha256"] == sha(DOCS["P4"]) and r3_p4["bytes"] == DOCS["P4"].stat().st_size,
            p4_sha256=sha(DOCS["P4"]), p4_bytes=DOCS["P4"].stat().st_size, statements=e_checks,
            precedence=order, ex1_true_tokens=ex1.count("true"), cited_via={"file": "DELIVERABLES-R3.json", "sha256": sha(HERE / "DELIVERABLES-R3.json"), "entry": r3_p4},
            scope_note="内核 verify_bundle 侧为实测；Web 适配层（checks_executed / checks_not_run 等）尚未实施，属方案约定，仅作文档机检",
            known_nits=known_nits)

    # ---- F
    integrity, ref = {}, {}
    for key, text in TEXT.items():
        lines = LINES[key]
        fences = sum(1 for line in lines if line.lstrip().startswith("```"))
        integrity[key] = {"path": DOCS[key].relative_to(ROOT).as_posix(), "bytes": DOCS[key].stat().st_size, "sha256": sha(DOCS[key]),
                          "lines": len(lines), "fences_balanced": fences % 2 == 0, "replacement_chars": text.count("\ufffd")}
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
        ref[key] = {"existing": len(exist), "planned_new": sorted(planned), "glob_or_runtime": sorted(glob_runtime), "unresolved": sorted(unresolved)}
    short = sorted(set(re.findall(r"`((?:n23-review-fix-20261125|probe-r4)/[^`]+)`", TEXT["P3"])))
    # 两种短写法：`n23-review-fix-20261125/…` 相对上一级（web-agent/），`probe-r4/…` 相对本目录（v3 §3 已注明）
    short_missing = [s for s in short if not ((HERE.parent / s).exists() or (HERE / s).exists())]
    named = [s for s in ("selfcheck_r4.py",) if s not in TEXT["P3"] or not (HERE / s).is_file()]
    section("F_references_and_integrity",
            all(v["fences_balanced"] and v["replacement_chars"] == 0 for v in integrity.values())
            and all(not v["unresolved"] for v in ref.values()) and not short_missing and not named,
            docs=integrity, referenced_paths=ref, short_refs_in_p3=short, short_refs_missing=short_missing, named_refs_missing=named)

    # ---- G
    code_changed = {d: changed_since(ROOT / d, ROUND_START) for d in ("quantstudio", "tests", "webapp", "scripts", "config")}
    flat = [p for v in code_changed.values() for p in v]
    other_lines = [{"path": p, "mtime": datetime.fromtimestamp((ROOT / p).stat().st_mtime).isoformat(timespec="seconds")}
                   for p in flat if "dispatch" in p or "iron-rules" in p]      # 调度治理线的台账工具，与本节点无关
    unattributed = [p for p in flat if not any(o["path"] == p for o in other_lines)]
    mine = changed_since(ROOT / "docs/evidence/web-agent", ROUND_START)
    mine_out = [p for p in mine if not p.startswith("docs/evidence/web-agent/n23-review-fix-20261125/")]
    section("G_zero_write_witness",
            not unattributed and not mine_out and not code_changed["quantstudio"] and not code_changed["webapp"],
            window_start="2026-11-26 00:15:00", code_and_config_changed_since=code_changed,
            changed_by_other_lines=other_lines, changed_unattributed=unattributed,
            evidence_files_changed_since=mine, evidence_changed_outside_this_node_dir=mine_out,
            note="全仓 git 状态指纹不作判据：其他调度线同期在 docs/handoff/ 与调度台账工具处写入，与本节点无关")

    out["all_pass"] = ok
    out["selfcheck_script_sha256"] = sha(Path(__file__))
    (HERE / "SELF-CHECK-R4.json").write_bytes((json.dumps(out, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
    print(json.dumps({"all_pass": ok, **{k[0]: v["pass"] for k, v in out.items() if k[:2] in ("A_", "B_", "C_", "D_", "E_", "F_", "G_")},
                      "B_removed": len(removed), "B_kept": len(v2_lines) - len(removed),
                      "C_counts": base["counts"]["by_status"], "D_statements": sum(j_checks.values()), "E_statements": sum(e_checks.values()),
                      "E_precedence": order, "G_code_changed": code_changed, "G_unattributed": unattributed, "G_outside": mine_out,
                      "failed": {k: [n for n, p in v.items() if p is False] for k, v in (("D", j_checks), ("E", e_checks)) if not all(v.values())}},
                     ensure_ascii=False, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
