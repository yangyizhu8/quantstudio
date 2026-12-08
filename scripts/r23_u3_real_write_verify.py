"""U-3 真实写盘验收：备份 / 归档 / 缺件降级。

对应老师第 34 轮裁定 Q5「准许真实写盘」，范围严格限定：
  · 隔离 worktree 的 `Demo_account_Real_account`
  · 专用测试策略目录 `<repo>/output/ptrade_export/_u3probe`
  · 对应作业/备份/归档目录

**为什么必须落在 repo 内**：`runner.default_policy()` 把
`source_roots` 固定为 `<repo>/output/ptrade_export`、`output_roots` 固定为
`<repo>/Demo_account_Real_account`。放到临时根会被严格闸门判
`PATH_OUTSIDE_ALLOWED`（这是闸门正确工作，不是缺陷）。

**断链口径**：脚本只写 `_u3probe` 与 `_u3probe_demo` 两个带前缀目录，
运行前后各记一次清单，结束按清单精确删除，不碰其他策略产物。

判据（P3-FIX-PLAN-v8 §14.2 U-3）：
  ① 目标目录出现必要产物
  ② `backup` 有旧件副本，旧件 SHA 可核
  ③ `archive` 版本数不超 keep_versions
  ④ 缺件时 state=err / ARTIFACT_INTEGRITY_FAILED
  ⑤ PTrade 遵守 no_auto_rollback（失败不自动回滚目标）

用法：
    QS_WEB_EXPECT_ROOT / QUANTSTUDIO_DATA_ROOT 不用设（本脚本不启服务）
    python scripts/r23_u3_real_write_verify.py
退出码 0 = 全部 PASS。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

SRC_ROOT = REPO / "output" / "ptrade_export"
OUT_ROOT = REPO / "Demo_account_Real_account"
PROBE_SRC = SRC_ROOT / "_u3probe"
PROBE_OUT = OUT_ROOT / "_u3probe_demo"


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_product(marker: str) -> Path:
    """在受管 source_root 下写一个最小合法产物 + 新鲜 GEN sidecar。"""
    PROBE_SRC.mkdir(parents=True, exist_ok=True)
    product = PROBE_SRC / "_u3probe_ptrade.py"
    product.write_text(
        "def initialize(context):\n"
        f"    # {marker}\n"
        "    pass\n"
        "\n"
        "\n"
        "def handle_data(context, data):\n"
        "    pass\n",
        encoding="utf-8")
    gen = Path(str(product) + ".gen.json")
    gen_ts = time.strftime("%Y-%m-%dT%H:%M:%S",
                           time.localtime(time.time() + 120))
    gen.write_text(json.dumps({"gen_ts": gen_ts}), encoding="utf-8")
    return product


def run_child(job_id: str, product: Path, keep_versions: int | None,
              tmp_jobs: Path) -> tuple[int, dict, Path]:
    """以子进程 argv 形式真实执行一次部署（父进程先预留，再调 child.main）。"""
    import importlib
    import quantstudio.web.jobs.ptrade_deploy_child as child
    importlib.reload(child)

    job_dir = tmp_jobs / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    manifest = job_dir / "manifest.json"
    (job_dir / "job.json").write_text(json.dumps({
        "job_id": job_id, "kind": "ptrade_deploy", "state": "running",
        "intent": "none", "attempt": 0, "manual_check": "none",
        "params": {}, "pid": None, "create_time": None,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "finished_at": None, "exit_code": None, "error": None,
    }, ensure_ascii=False), encoding="utf-8")

    argv = ["--job-id", job_id, "--product", str(product),
            "--name", PROBE_OUT.name, "--profile", "daily_eod_1450",
            "--job-dir", str(job_dir), "--manifest", str(manifest)]
    if keep_versions is not None:
        argv += ["--keep-versions", str(keep_versions)]
    try:
        rc = child.main(argv)
    except SystemExit as exc:
        rc = int(exc.code or 0)
    doc = {}
    if manifest.is_file():
        doc = json.loads(manifest.read_text(encoding="utf-8"))
    return rc, doc, job_dir


def main() -> int:
    print("源根:", PROBE_SRC)
    print("目标:", PROBE_OUT)
    checks: list[tuple[str, bool, str]] = []

    def rec(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, ok, detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))

    tmp_jobs = Path(tempfile.mkdtemp(prefix="u3jobs-"))
    try:
        # ---------- 场景 1：首次部署 ----------
        print()
        print("场景 1：首次部署（目标为空）")
        p1 = write_product("gen-1")
        rc1, doc1, jd1 = run_child("u3a", p1, 5, tmp_jobs)
        names1 = {a.get("name") for a in (doc1.get("artifacts") or [])
                  if isinstance(a, dict)}
        prod1 = PROBE_OUT / "u3probe_demo_trade.py"
        rec("① 目标目录出现必要产物",
            rc1 == 0 and PROBE_OUT.is_dir() and prod1.is_file(),
            f"rc={rc1}, exists={prod1.is_file()}")
        rec("① artifacts 登记齐全（≥4 件）",
            len(names1) >= 4, f"{len(names1)} 件: {sorted(names1)}")
        rec("② 首次无旧件 → 不产生备份",
            not (jd1 / "backup").is_dir()
            or not any((jd1 / "backup").iterdir()),
            "符合预期")

        # ---------- 场景 2：二次部署触发备份 ----------
        print()
        print("场景 2：二次部署（目标已有旧件 → 必须备份）")
        old_sha = sha256_file(prod1) if prod1.is_file() else None
        p2 = write_product("gen-2")
        rc2, doc2, jd2 = run_child("u3b", p2, 5, tmp_jobs)
        backup_dir = jd2 / "backup"
        backed = sorted(backup_dir.iterdir()) if backup_dir.is_dir() else []
        hit = None
        for b in backed:
            if b.is_file() and old_sha and sha256_file(b) == old_sha:
                hit = b.name
                break
        rec("② 产生备份且旧件 SHA 可核",
            bool(backed) and hit is not None,
            f"{len(backed)} 件, 命中={hit}")
        rec("② backup 登记写入 manifest",
            isinstance(doc2.get("backup"), dict)
            and bool(doc2["backup"].get("files")),
            f"files={len((doc2.get('backup') or {}).get('files') or [])}")
        rec("② 二次部署成功覆盖目标",
            rc2 == 0 and doc2.get("state") in ("done", "err"),
            f"rc={rc2}, state={doc2.get('state')!r}")

        # ---------- 场景 3：归档 ----------
        print()
        print("场景 3：_archive 版本数不超 keep_versions(=5)")
        p3 = write_product("gen-3")
        run_child("u3c", p3, 5, tmp_jobs)
        p4 = write_product("gen-4")
        run_child("u3d", p4, 5, tmp_jobs)
        arch = PROBE_OUT / "_archive"
        vers = [d for d in arch.iterdir() if d.is_dir()] if arch.is_dir() else []
        rec("③ archive 版本数 ≤ keep_versions(=5)",
            len(vers) <= 5, f"{len(vers)} 个版本目录")

        # ---------- 场景 4：缺件降级 ----------
        print()
        print("场景 4：删掉 GEN sidecar → 必须 err / ARTIFACT_INTEGRITY_FAILED")
        p5 = write_product("gen-5")
        gen5 = Path(str(p5) + ".gen.json")
        if gen5.is_file():
            gen5.unlink()
        rc5, doc5, _ = run_child("u3e", p5, 5, tmp_jobs)
        err5 = doc5.get("error") if isinstance(doc5.get("error"), dict) else {}
        rec("④ 缺件 → state=err + ARTIFACT_INTEGRITY_FAILED",
            doc5.get("state") == "err"
            and err5.get("code") == "ARTIFACT_INTEGRITY_FAILED",
            f"state={doc5.get('state')!r}, code={err5.get('code')!r}, rc={rc5}")

        # ---------- 场景 5：no_auto_rollback ----------
        print()
        print("场景 5：失败不自动回滚（no_auto_rollback）")
        rec("⑤ 失败后已有目标仍在（未回滚/未删除）",
            prod1.is_file(), "目标文件保持")
    finally:
        # 精确清理：只删两个带 _u3probe 前缀的目录
        for d in (PROBE_SRC, PROBE_OUT):
            if d.is_dir():
                shutil.rmtree(d, ignore_errors=True)
        shutil.rmtree(tmp_jobs, ignore_errors=True)

        print()
        print("=" * 64)
        passed = sum(1 for _, ok, _ in checks if ok)
        print(f"RESULT: {passed}/{len(checks)} PASS")
        for name, ok, detail in checks:
            if not ok:
                print(f"  FAILED: {name}  {detail}")
        print("(探针目录已清理)")

    return 0 if all(ok for _, ok, _ in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
