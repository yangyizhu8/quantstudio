# 归档序号复用缺陷 · 短方案

- 立项：老师第 38 轮裁定「U-3 裁剪发现独立基线缺陷……单列缺陷起短方案」
- 复现：`scripts/r23_archive_seq_reuse_repro.py`（**REPRODUCED**）
- 判型：**纯恢复型**（让归档回到「保留最近 N 个真实历史版本」的既定契约）
- 基线：`0fa45110` → 候选 `11745d39`（本缺陷未修）

---

## 1 问题（已复现，非推断）

`quantstudio/ptrade_deploy/deliver.py:64-88` `_archive_previous()`：

```python
seq = 1
while (arch_root / f"v{seq:03d}").exists():
    seq += 1                                   # ← A：取「第一个空号」
dest = arch_root / f"v{seq:03d}"
dest.mkdir(parents=True, exist_ok=True)
for path in files:
    path.replace(dest / path.name)
if keep_versions is not None and keep_versions > 0:
    versions = sorted(p for p in arch_root.iterdir() if p.is_dir())
    for old in versions[:-keep_versions]:      # ← B：按目录名当版本先后
        for f in old.iterdir():
            f.unlink()
        old.rmdir()
```

两处缺陷**复合**：

- **A（序号复用）**：`seq` 取「第一个空号」。裁剪删掉 `v001` 后，`seq` 又从 1 开始
  ⇒ 新版本被写进 `v001`。
- **B（按名排序当新旧）**：紧接着 `sorted()` 把 `v001` 排在最前 ⇒ 被当作
  「最旧」**立即删除**。

⇒ 净效果：**最新版本刚写入就被删，归档冻结在旧内容**。

## 2 实测（`keep_versions=5`，连续 8 次）

| 轮次 | 目录名 | 内容标记 |
|---|---|---|
| 1..5 | v001..v00N | 1..N（正常增长） |
| 6 | v002..v006 | 2..6（v001 被裁，符合预期） |
| **7** | v002..v006 | **2..6（未变）** ← 第 7 版丢失 |
| **8** | v002..v006 | **2..6（未变）** ← 第 8 版丢失 |

期望（第 8 次后）：内容应为 `3,4,5,6,7`（最近 5 个历史版本）。
实际：`2,3,4,5,6` —— 归档自第 6 次起**完全冻结**。

⚠ 由此撤回一项此前读数：我在 U-3 报告中写的「超限后保留最近 5 版并删最旧」
**只看了目录名，未核内容**，结论不成立。老师「暂不签认」正确。

---

## 3 方案

### 3.1 精确改法（老师第 39 轮批准写域：仅 `_archive_previous()`）

**文件**：`quantstudio/ptrade_deploy/deliver.py`
**函数**：`_archive_previous`
**写域**：仅该函数体 + 模块级 `import re`（若未导入）。不动其它任何函数。

```python
# 修前 L76-88
seq = 1
while (arch_root / f"v{seq:03d}").exists():
    seq += 1
dest = arch_root / f"v{seq:03d}"
...
versions = sorted(p for p in arch_root.iterdir() if p.is_dir())
for old in versions[:-keep_versions]:
    for f in old.iterdir():
        f.unlink()
    old.rmdir()

# 修后
_nums = []
for p in arch_root.iterdir():
    m = re.fullmatch(r"v(\d{3,})", p.name)
    if m and p.is_dir():
        _nums.append(int(m.group(1)))
seq = (max(_nums) + 1) if _nums else 1          # A: 最大号+1，禁回填
dest = arch_root / f"v{seq:03d}"
dest.mkdir(parents=True, exist_ok=True)
for path in files:
    path.replace(dest / path.name)

if keep_versions is not None and keep_versions > 0:
    versions = sorted(
        (p for p in arch_root.iterdir()
         if p.is_dir() and re.fullmatch(r"v\d{3,}", p.name)),
        key=lambda p: int(p.name[1:]))          # B: 数值序，非字典序
    for old in versions[:-keep_versions]:
        for f in old.iterdir():
            f.unlink()
        old.rmdir()
```

要点：
- **A** 序号 = 现存最大数字编号 + 1（`v999` → `v1000`，格式 `%03d` 自动放宽）
- **B** 裁剪按 `int(name[1:])` 数值序；字典序在 `v1000` 处会错位（`v1000 < v999`）
- 逻辑删除仍逐文件 `unlink()` + `rmdir()`（保持原语义，不换成 `rmtree`）
- `keep_versions` 语义不变：`None`=不限；`0`=关闭；`N>0`=保留最近 N 份

### 3.2 为什么修 A 就能止住「冻结」

A 修好后序号单调递增，永不回填已删号码 ⇒ `sorted()` 的最小名始终是
真正的旧版本，B 的「删最旧」恢复正确语义。B 的数值序修正属加固，
可与 A 一并落地（同一函数、同一语义）。

### 3.3 明确不做

- 不改 `keep_versions` 白名单（`null/10/5` 不变）；
- 不改归档目录命名规则（仍 `vNNN`，保证可复跑确定性，见函数 docstring）；
- 不改 `_archive_previous` 的调用方与调用时机；
- 不改 `deliver.py` 其它函数。

---

## 4 验收判据（V1–V7，老师第 39 轮口径）

| # | 判据 | 断言方式 |
|---|---|---|
| **V1** | 首次部署**不归档** | 目标目录无 `_archive/` 或为空 |
| **V2** | 归档增长至 5 版后开始裁旧 | 第 2~6 次逐次 +1 至 5；第 7 次起数量恒为 5 |
| **V3** | **第 8 次部署后归档保留第 3–7 版**（内容或 SHA 证明） | 逐目录读出**内容标记**（或 SHA），断言集合 = {3,4,5,6,7} |
| **V4** | 覆盖 `v999` → `v1000`（序号跨位数） | 预置 v999 后部署，新目录名 = `v1000`，且裁剪按数值序 |
| **V5** | `keep_versions=None` 不限份数 | 连续 8 次后归档数 = 7（第 1 次不归档），无裁剪 |
| **V6** | `keep_versions=0` 关闭归档 | 目标目录始终无 `_archive/` |
| **V7** | `keep_versions=10` 保留最近 10 版 | 连续 12 次后数量 = 10，内容为第 2–11 版 |

**V3 是必检项**：本缺陷正是「只看目录名不看内容」才漏掉——U-3 报告的误判也源于此。
**V4 是本修新增覆盖**：修前「第一个空号」策略在 v999 后仍取 v999+1 不会错，
但改为 max+1 后需证明跨位数行为正确，且裁剪数值序不退化。

### 4.1 证据脚本

扩充 `scripts/r23_archive_seq_reuse_repro.py` 为判据脚本（或新增
`scripts/r23_archive_v1v7.py`）：逐条输出 V1–V7 的 PASS/FAIL 与读数，
退出码 0 = 全过。**必须打印每版内容标记/SHA**，不打印只看目录名。

## 5 回退

单函数改动。回退 = 恢复 `_archive_previous` 原实现，`git diff` 逐位可核。

---

## 6 与 U-3 的关系

- U-3 的 9/9（首次产物／备份旧件 SHA／缺件降级／no_auto_rollback）**不受本缺陷影响**，仍成立；
- U-3 中「archive 版本数 ≤ keep_versions」一项**仅数量成立、内容不成立**，
  该子项在本缺陷修复并复验前**不签认**；
- 本缺陷修复后须**重跑 U-3 场景 3**，按内容标记重新出具读数。

---

## 7 知识反哺检索留痕（铁律 21/22 · R1）

知识反哺：[无命中] `knowledge/**` 未检索到「序号回填/复用致最新版被删」
／「归档保留 N 版」相关条目，2026-12-09

## 8 送审点（老师第 39 轮已裁定「同意纳入本批」）

老师已裁定：
- **同意纳入本批**；生产写域限 `deliver.py` 的 `_archive_previous()`；**归档修复独立提交**
- 要求：先贴改法与 V1–V7，**通过短方案审核后施工**

待审核确认三点：
1. §3.1 精确改法（A 最大号+1 / B 数值序 / 保留 unlink+rmdir 语义）是否可施工？
2. §4 的 **V1–V7** 是否即为验收口径？其中 **V3 必核内容标记/SHA**、**V4 覆盖 v999→v1000**。
3. 修后 U-3 场景 3 是否需连同「保留最近 5 版」重新出具完整读数再签认？
