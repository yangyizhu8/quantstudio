"""归档序号复用缺陷：V1–V7 判据脚本（老师第 39 轮口径）。

判据（老师裁定）：
  V1 首次部署**不归档**
  V2 归档增长至 5 版后开始裁旧
  V3 **第 8 次部署后归档保留第 3–7 版**（内容或 SHA 证明）
  V4 覆盖 `v999` → `v1000`（序号跨位数，且裁剪按数值序）
  V5 `keep_versions=None` 不限份数
  V6 `keep_versions=0` 关闭归档
  V7 `keep_versions=10` 保留最近 10 版

关键纪律：**每版必须读出内容标记/SHA**，只看目录名会漏掉本轮缺陷
（U-3 报告的误判正是只核了目录名）。

用法：
    python scripts/r23_archive_v1v7.py
退出码 0 = V1–V7 全过；非 0 = 有 FAIL（修前预期 V3/V4 挂）。
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from quantstudio.ptrade_deploy.deliver import _archive_previous  # noqa: E402

checks: list[tuple[str, bool, str]] = []


def rec(name: str, ok: bool, detail: str = "") -> None:
    checks.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))


def marks(arch: Path) -> dict[str, str]:
    """{目录名: 内容标记}；读不到内容标 '?'。"""
    out: dict[str, str] = {}
    if not arch.is_dir():
        return out
    for d in sorted(p for p in arch.iterdir() if p.is_dir()):
        f = d / "product.py"
        out[d.name] = (f.read_text(encoding="utf-8").replace("VERSION=", "")
                       if f.is_file() else "?")
    return out


def deploy(out: Path, ver: int, keep) -> None:
    """**先归档旧版，再写新版**——与 deliver.py 生产调用顺序一致。

    顺序很关键：首次部署时 out_dir 为空 ⇒ `_archive_previous` 早退 ⇒ 不归档
    （这就是 V1 的语义）。若先写后归档，会把「当前版」误当旧版归档。
    """
    _archive_previous(out, keep)
    (out / "product.py").write_text(f"VERSION={ver}", encoding="utf-8")


def run_seq(out: Path, rounds: int, keep) -> list[dict[str, str]]:
    """连续 rounds 次部署，返回每轮后的归档快照。"""
    out.mkdir(parents=True, exist_ok=True)
    snaps = []
    for i in range(1, rounds + 1):
        deploy(out, i, keep)
        snaps.append(marks(out / "_archive"))
    return snaps


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="arch-v17-"))
    try:
        # ---------------- V1：首次部署不归档 ----------------
        print("V1：首次部署不归档")
        o = tmp / "v1"
        s = run_seq(o, 1, 5)
        rec("V1 第 1 次后归档为空", s[0] == {}, f"{s[0]}")

        # ---------------- V2：增长至 5 版后裁旧 ----------------
        print()
        print("V2：归档增长至 5 版后开始裁旧（keep=5）")
        o = tmp / "v2"
        s = run_seq(o, 8, 5)
        counts = [len(x) for x in s]
        rec("V2 第 2~6 次逐次 +1 至 5",
            counts[:6] == [0, 1, 2, 3, 4, 5], f"counts={counts[:6]}")
        rec("V2 第 7、8 次恒为 5（开始裁旧）",
            counts[6:] == [5, 5], f"counts[6:]={counts[6:]}")

        # ---------------- V3：第 8 次后保留第 3–7 版（内容） ----------------
        print()
        print("V3：第 8 次后归档内容应为第 3–7 版")
        last = s[-1]
        actual = sorted(last.values(), key=lambda v: int(v) if v.isdigit() else 999)
        rec("V3 归档内容 = {3,4,5,6,7}", actual == ["3", "4", "5", "6", "7"],
            f"实际 {actual}（目录 {list(last.keys())}）")

        # ---------------- V4：v995–v999 预置满 5 版 → 新增 v1000、删 v995 -------
        print()
        print("V4：预置 v995–v999（满 5 版）→ 断言新增 v1000 且删除 v995")
        o = tmp / "v4"
        arch = o / "_archive"
        for n in range(995, 1000):
            d = arch / f"v{n}"
            d.mkdir(parents=True)
            (d / "product.py").write_text(f"VERSION={n}", encoding="utf-8")
        o.mkdir(parents=True, exist_ok=True)
        # 产出一版待归档内容（先有旧产物，再部署新版）
        (o / "product.py").write_text("VERSION=1000", encoding="utf-8")
        _archive_previous(o, 5)
        s4 = marks(o / "_archive")
        names = sorted(s4.keys(), key=lambda n: int(n[1:]))
        rec("V4 新增目录为 v1000（最大号+1，非回填 v001）",
            "v1000" in s4, f"目录 {names}")
        rec("V4 删除最旧 v995（按数值序裁剪）",
            "v995" not in s4, f"目录 {names}")
        rec("V4 保留 v996–v999（4 版）+ v1000 = 5 版",
            names == ["v996", "v997", "v998", "v999", "v1000"], f"目录 {names}")

        # ---------------- V5：None 不限份数 ----------------
        print()
        print("V5：keep_versions=None 不限份数")
        o = tmp / "v5"
        s5 = run_seq(o, 8, None)
        rec("V5 连续 8 次后归档数 = 7（第 1 次不归档、不裁剪）",
            len(s5[-1]) == 7, f"count={len(s5[-1])}")
        rec("V5 内容为第 1–7 版",
            sorted(s5[-1].values(), key=int) == [str(i) for i in range(1, 8)],
            f"{sorted(s5[-1].values(), key=int)}")

        # ---------------- V6：0 关闭归档 ----------------
        print()
        print("V6：keep_versions=0 关闭归档")
        o = tmp / "v6"
        s6 = run_seq(o, 4, 0)
        rec("V6 始终无归档", all(x == {} for x in s6), f"{[len(x) for x in s6]}")

        # ---------------- V7：keep=10 保留最近 10 版 ----------------
        print()
        print("V7：keep_versions=10 保留最近 10 版")
        o = tmp / "v7"
        s7 = run_seq(o, 12, 10)
        rec("V7 连续 12 次后归档数 = 10", len(s7[-1]) == 10, f"count={len(s7[-1])}")
        rec("V7 内容为第 2–11 版",
            sorted(s7[-1].values(), key=int) == [str(i) for i in range(2, 12)],
            f"{sorted(s7[-1].values(), key=int)}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        print()
        print("=" * 66)
        passed = sum(1 for _, ok, _ in checks if ok)
        print(f"RESULT: {passed}/{len(checks)} PASS")
        for name, ok, detail in checks:
            if not ok:
                print(f"  FAILED: {name}  {detail}")
        print("(临时根已清理)")

    return 0 if all(ok for _, ok, _ in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
