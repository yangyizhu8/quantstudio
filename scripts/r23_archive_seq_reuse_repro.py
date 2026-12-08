"""归档版本号复用缺陷复现（老师第 38 轮发现，独立基线缺陷）。

## 缺陷

`quantstudio/ptrade_deploy/deliver.py:76-88` 的 `_archive_previous()`：

```python
seq = 1
while (arch_root / f"v{seq:03d}").exists():
    seq += 1                      # ← 取「第一个空号」，不是「最大号 +1」
dest = arch_root / f"v{seq:03d}"
...
versions = sorted(p for p in arch_root.iterdir() if p.is_dir())
for old in versions[:-keep_versions]:   # ← 按目录名排序当作版本先后
```

裁剪删掉 `v001` 后，`seq` 从 1 重新开始 ⇒ 新版本被写进 **`v001`**；
紧接着按目录名排序时 `v001` 是最小名 ⇒ 被当作「最旧」**立刻删除**。
后果：**最新版本被删，归档冻结在旧内容**。

## 本脚本判定

连续写入带内容标记的 N 个版本，逐次核对每个归档目录的**内容标记**（不只目录名）。
退出码：0 = 缺陷存在（复现成功）；1 = 未见缺陷。
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from quantstudio.ptrade_deploy.deliver import _archive_previous  # noqa: E402

KEEP = 5
ROUNDS = 8


def snapshot(arch: Path) -> dict[str, str]:
    """返回 {目录名: 内容标记}；读不到内容的标 '?'。"""
    out: dict[str, str] = {}
    if not arch.is_dir():
        return out
    for d in sorted(p for p in arch.iterdir() if p.is_dir()):
        f = d / "product.py"
        out[d.name] = (f.read_text(encoding="utf-8").replace("VERSION=", "")
                       if f.is_file() else "?")
    return out


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="arch-reuse-"))
    out = tmp / "demo"
    out.mkdir()
    print(f"keep_versions = {KEEP}，连续写入 {ROUNDS} 个版本")
    print("（内容标记 = 写入该版本时的序号；目录名 = 归档序号）")
    print()

    rows: list[tuple[int, dict[str, str]]] = []
    try:
        for i in range(1, ROUNDS + 1):
            # 与生产一致：**先归档旧版，再写新版**（顺序颠倒会把当前版误当旧版）
            _archive_previous(out, KEEP)
            (out / "product.py").write_text(f"VERSION={i}", encoding="utf-8")
            snap = snapshot(out / "_archive")
            rows.append((i, snap))
            marks = sorted(snap.values(), key=lambda s: (s == "?", s))
            print(f"  第 {i} 次写入（当前内容 {i}）")
            print(f"    目录名 : {list(snap.keys())}")
            print(f"    内容   : {marks}")

        print()
        print("=" * 66)
        # 判据：最后一次写入后，归档里应含有「最近 KEEP 个历史版本」，
        # 且最新写入的那一版必须真在归档里（或至少归档内容随轮次推进）。
        last_round, last_snap = rows[-1]
        prev_round, prev_snap = rows[-2]

        frozen = last_snap == prev_snap and last_snap != {}
        reused = any(k not in {f"v{j:03d}" for j in range(1, last_round)}
                     for k in last_snap)

        # 期望：第 R 次写入后，归档应保留第 max(1,R-KEEP) .. R-1 版
        expect = [str(j) for j in range(max(1, last_round - KEEP), last_round)]  # 3..7
        actual = sorted(last_snap.values())

        print(f"第 {last_round} 次后归档内容 = {actual}")
        print(f"      期望（最近 {KEEP} 个历史版本）= {expect}")
        print()
        if frozen:
            print("REPRODUCED —— 归档完全冻结")
            print(f"  第 {last_round-1} 次与第 {last_round} 次归档内容**完全相同** {actual}")
            print("  原因：新版本写入被复用的最小号目录（如 v001），随即被当作最旧删除")
            return 0
        if actual != expect:
            print("REPRODUCED —— 归档版本与期望不符")
            print(f"  实际 {actual} ≠ 期望 {expect}")
            if reused:
                print("  并且出现目录号复用（早期已删的 vNNN 被重新占用）")
            return 0
        print("NOT REPRODUCED —— 归档符合期望")
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        print("(临时根已清理)")


if __name__ == "__main__":
    raise SystemExit(main())
