# -*- coding: utf-8 -*-
"""n23-review-fix-20261125 批自检：只读核对，只写 SELF-CHECK.json。

核什么：
  A 冻结与原件未动：P3 冻结锚 106 件、三份被审原件、登记件（registry/映射/条件边/事实 r6/回执）；
  B 关闭表覆盖：三份复核件的每个发现编号都出现在对应新版的关闭表里；
  C 文档完整：代码围栏成对、无替换字符；
  D r7 草案：未登记状态、T-D 与全部谓词和条件边较 r6 不变、所有任务 dispatch=false；
  E 引用路径：新版文档里引用的仓库路径要么存在，要么属于已申报的新增件；
  F 保留度：v3 的非空行有多少逐字留在 v4（仅报告）。

用法（仓库根）：python docs/evidence/web-agent/n23-review-fix-20261125/selfcheck.py
退出码：0=A–E 全过；1=有不符项。
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
HERE = Path(__file__).resolve().parent
ADM = ROOT / "docs/evidence/web-agent/node23-admission-20261124"
REV = ROOT / "docs/handoff/dispatch-work-package-review-20261125-8509527b"
SHADOW = ROOT / ".dispatcher-federation/handoff/dispatch-shadow/20261120"
DOCS = {
    "P3": HERE / "P3-FIX-PLAN.md",
    "J3": HERE / "J3-DESIGN-v4.md",
    "P4": HERE / "P4-PREFLIGHT-v4.md",
}
V3 = {
    "J3": ROOT / "docs/evidence/web-agent/delivery-import-l3-20261124/DESIGN.md",
    "P4": ROOT / "docs/evidence/web-agent/m2-p4-delivery-20261124/preflight.md",
}
#: 新版文档里引用、但按方案尚未创建的文件与目录（属于已申报的新增件）
PLANNED = {
    "tests/test_web_deploy_ptrade_fix.py", "webapp/src/pages/deployFollow.ts",
    "webapp/tests/deploy-follow.test.ts", "webapp/tools/verify_deploy_follow.py",
    "docs/evidence/web-agent/m2-p3-ptrade-20261122/p3-fix",
    "docs/evidence/web-agent/m2-p4-delivery-20261124/anchor",
    "docs/evidence/web-agent/m2-p4-delivery-20261124/IMPLEMENTATION.md",
    "docs/evidence/web-agent/m2-run-v10-",
    "webapp/src/pages/delivery/verdict.ts", "webapp/tests/delivery-verdict.test.ts",
    "webapp/tools/verify_delivery_page.py", "webapp/src/pages/DeliveryPage.vue",
    "tests/test_web_delivery.py", "quantstudio/web/api/delivery.py",
    "quantstudio/web/services/delivery_svc.py", "quantstudio/web/jobs/delivery_child.py",
    "quantstudio/delivery/l3_text.py", "tests/test_delivery_confirm_levels.py",
    "docs/evidence/web-agent/delivery-import-l3-20261124/anchor",
    "docs/evidence/web-agent/delivery-import-l3-20261124/IMPLEMENTATION.md",
}
PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_<>])((?:quantstudio|webapp|tests|docs|specs|data|scripts|config)/"
    r"[A-Za-z0-9_./\-]+(?:\.(?:py|ts|vue|md|json|txt|mjs))?)"
)
#: 运行期才产生、不属于仓库文件的目录
RUNTIME_DIRS = {"data/web_agent_audit", "data/snapshots", "data/exports"}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    out = {"tool": "n23-review-fix selfcheck", "observed_at": datetime.now().astimezone().isoformat(timespec="seconds")}
    ok = True

    def section(name, passed, **detail):
        nonlocal ok
        ok = ok and passed
        out[name] = {"pass": bool(passed), **detail}

    # ---- A 冻结与原件
    manifest = json.loads((ROOT / "docs/evidence/web-agent/m2-p3-ptrade-20261122/p3-strictify/anchor/manifest-after.json")
                          .read_text(encoding="utf-8"))["files"]
    anchor_bad = sorted(p for p, m in manifest.items()
                        if not (ROOT / p).is_file() or sha(ROOT / p) != m["sha256"])
    reviews = {k: json.loads((REV / f"N23-{k}-review.json").read_text(encoding="utf-8")) for k in ("P3", "J3", "P4")}
    reviewed = []
    for k, rev in reviews.items():
        items = rev["reviewed"] if isinstance(rev["reviewed"], list) else [rev["reviewed"]]
        for item in items:
            reviewed.append({"path": item["path"], "expected": item["sha256"],
                             "actual": sha(ROOT / item["path"]) if (ROOT / item["path"]).is_file() else None})
    receipt = json.loads((ADM / "registration-receipt-N23-R6.json").read_text(encoding="utf-8"))
    after = receipt["after"]
    reg_items = [
        ("registry", ROOT / after["registry_path"], after["registry_sha256"]),
        ("mapping", ROOT / after["mapping_path"], after["mapping_sha256"]),
        ("condition_edge_registry", ROOT / after["condition_edge_registry_path"], after["condition_edge_registry_sha256"]),
        ("facts_r6", ROOT / after["facts_path"], after["facts_sha256"]),
        ("lint_tool", ROOT / after["lint_tool_path"], after["lint_tool_sha256"]),
        ("receipt", ADM / "registration-receipt-N23-R6.json",
         "4b2482540352f284a745bfab8a77edb2f42e611bd0081f835deb26e8aa2ca653"),
        ("roster", ROOT / "docs/handoff/dispatch/session-name-registry.md", after["roster_sha256"]),
        ("graph", ROOT / "docs/handoff/dispatch-graph.md", after["graph_sha256"]),
        ("graph_mirror", ROOT / "docs/handoff/dispatch/dispatch-graph.md", after["graph_mirror_sha256"]),
    ]
    reg_rows = [{"item": n, "expected": e, "actual": sha(p)} for n, p, e in reg_items]
    must_match = [r for r in reg_rows if r["item"] not in ("roster", "graph", "graph_mirror")]
    changed_by_handoff = [r["item"] for r in reg_rows if r["item"] in ("roster", "graph", "graph_mirror") and r["expected"] != r["actual"]]
    section("A_frozen_and_originals",
            not anchor_bad and all(r["actual"] == r["expected"] for r in reviewed)
            and all(r["actual"] == r["expected"] for r in must_match),
            anchor_files=len(manifest), anchor_mismatched=anchor_bad,
            reviewed_originals=reviewed, registration_items=reg_rows,
            changed_by_handoff_batch=changed_by_handoff)

    # ---- B 关闭表覆盖
    cov = {}
    for key, doc in DOCS.items():
        text = doc.read_text(encoding="utf-8")
        i = text.index("## 0A")
        j = text.find("\n---", i)
        table = text[i:j if j > 0 else len(text)]
        ids = [f[0] for f in reviews[key]["findings"]]
        cov[key] = {"findings": ids, "missing_from_closure_table": [x for x in ids if not re.search(r"\|\s*%s\s*\|" % re.escape(x), table)]}
    section("B_closure_coverage", all(not v["missing_from_closure_table"] for v in cov.values()), **cov)

    # ---- C 文档完整
    doc_rows = {}
    for key, doc in DOCS.items():
        text = doc.read_text(encoding="utf-8")
        fences = sum(1 for line in text.splitlines() if line.lstrip().startswith("```"))
        doc_rows[key] = {"path": doc.relative_to(ROOT).as_posix(), "bytes": doc.stat().st_size, "sha256": sha(doc),
                         "lines": text.count("\n") + 1, "fence_lines": fences, "fences_balanced": fences % 2 == 0,
                         "replacement_chars": text.count("\ufffd")}
    section("C_document_integrity", all(r["fences_balanced"] and r["replacement_chars"] == 0 for r in doc_rows.values()), docs=doc_rows)

    # ---- D r7 草案
    r7 = json.loads((HERE / "task-registration-facts-r7-draft.json").read_text(encoding="utf-8"))
    r6 = json.loads((ADM / "task-registration-facts-r6.json").read_text(encoding="utf-8"))
    t7 = {t["task_instance_id"]: t for t in r7["tasks"]}
    t6 = {t["task_instance_id"]: t for t in r6["tasks"]}
    same_pred = all(t7[k]["unblock_predicate"] == t6[k]["unblock_predicate"] and t7[k]["decision_class"] == t6[k]["decision_class"]
                    and t7[k]["owner_session"] == t6[k]["owner_session"] and t7[k]["state"] == t6[k]["state"] for k in t6)
    section("D_r7_draft",
            r7["status"] == "DRAFT_FOR_REGISTRATION" and t7["BIZ02.P2_SMOKE_WINDOW"] == t6["BIZ02.P2_SMOKE_WINDOW"]
            and r7["condition_edges"] == r6["condition_edges"] and r7["edge_defaults"] == r6["edge_defaults"]
            and same_pred and all(t["dispatch"] is False for t in r7["tasks"])
            and r7["mapping_rows"] == r6["mapping_rows"] and r7["rulings"] == r6["rulings"],
            revision=r7["revision"], status=r7["status"], t_d_unchanged=t7["BIZ02.P2_SMOKE_WINDOW"] == t6["BIZ02.P2_SMOKE_WINDOW"],
            predicates_unchanged=same_pred, edges_unchanged=r7["condition_edges"] == r6["condition_edges"],
            tokens=len(r7["condition_tokens"]), edges=len(r7["condition_edges"]),
            dispatch_false_all=all(t["dispatch"] is False for t in r7["tasks"]),
            token_values={t["condition_ref"]: t["current_value"] for t in r7["condition_tokens"]})

    # ---- E 引用路径
    ref = {}
    for key, doc in DOCS.items():
        exist, planned, glob_or_runtime, unresolved = set(), set(), set(), set()
        for m in PATH_RE.finditer(doc.read_text(encoding="utf-8")):
            token = m.group(1).rstrip(".-,;:)")
            if (ROOT / token).exists():
                exist.add(token)
            elif any(token.startswith(p.rstrip("-/")) for p in PLANNED):
                planned.add(token)
            elif token.endswith("_") or token.rstrip("/") in RUNTIME_DIRS:
                glob_or_runtime.add(token)     # 通配写法（verify_*.py）或运行期才产生的目录
            else:
                unresolved.add(token)
        ref[key] = {"existing": sorted(exist), "planned_new": sorted(planned),
                    "glob_or_runtime": sorted(glob_or_runtime), "unresolved": sorted(unresolved)}
    section("E_referenced_paths", all(not v["unresolved"] for v in ref.values()), **ref)

    # ---- F 保留度（仅报告）
    keep = {}
    for key, src in V3.items():
        old = [ln for ln in src.read_text(encoding="utf-8").splitlines() if ln.strip()]
        new = set(DOCS[key].read_text(encoding="utf-8").splitlines())
        missing = [ln for ln in old if ln not in new]
        keep[key] = {"v3_nonblank_lines": len(old), "kept_verbatim": len(old) - len(missing),
                     "ratio": round((len(old) - len(missing)) / len(old), 4), "v3_lines_not_kept": len(missing)}
    out["F_v3_preservation_report_only"] = keep

    out["all_pass"] = ok
    out["selfcheck_script_sha256"] = sha(Path(__file__))
    (HERE / "SELF-CHECK.json").write_bytes((json.dumps(out, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
    print(json.dumps({"all_pass": ok,
                      "A": out["A_frozen_and_originals"]["pass"], "anchor_mismatched": len(anchor_bad),
                      "B": out["B_closure_coverage"]["pass"], "C": out["C_document_integrity"]["pass"],
                      "D": out["D_r7_draft"]["pass"], "E": out["E_referenced_paths"]["pass"],
                      "unresolved": {k: v["unresolved"] for k, v in ref.items() if v["unresolved"]},
                      "F": keep}, ensure_ascii=False, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
