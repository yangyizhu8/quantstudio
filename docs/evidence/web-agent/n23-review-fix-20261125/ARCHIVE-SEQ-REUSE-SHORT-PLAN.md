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

### 3.1 改法（一处函数，两项修正）

**文件**：`quantstudio/ptrade_deploy/deliver.py`
**函数**：`_archive_previous`

**修正 A**：序号取「已存在的最大序号 + 1」，而非第一个空号：

```python
nums = []
for p in arch_root.iterdir():
    m = re.fullmatch(r"v(\d{3,})", p.name)
    if m and p.is_dir():
        nums.append(int(m.group(1)))
seq = (max(nums) + 1) if nums else 1
```

**修正 B**：裁剪顺序按**序号数值**，不按目录名字典序：

```python
versions = sorted(
    (p for p in arch_root.iterdir()
     if p.is_dir() and re.fullmatch(r"v\d{3,}", p.name)),
    key=lambda p: int(p.name[1:]))
for old in versions[:-keep_versions]:
    shutil.rmtree(old, ignore_errors=True)
```

> 注：`v001..v999` 范围内字典序与数值序一致，但一旦超过 `v1000` 就会
> `v1000 < v999` 错位。当前 `%03d` 格式在 999 以内安全，但改用数值序
> 顺带消除该隐患，属同一修复的最小必要范围。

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

## 4 验收判据

| # | 判据 | 方式 |
|---|---|---|
| V1 | `scripts/r23_archive_seq_reuse_repro.py` 转 **NOT REPRODUCED** | 8 轮写入，末轮内容应 = `3,4,5,6,7` |
| V2 | 序号**单调递增**，不复用已删号码 | 断言 8 轮中目录名集合只增不减，且最大号 == 轮次 |
| V3 | 每轮**内容标记**与该版本一致（不只看目录名） | 逐轮核 `product.py` 内容 |
| V4 | `keep_versions=None`（不限份数）行为不变 | 不复用修正前后都不裁剪 |
| V5 | `keep_versions=0`（关闭归档）行为不变 | 直接 return，不建目录 |
| V6 | 既有 13 套件零衰减 | 当前 201 passed |
| V7 | PTrade 部署产物生成路径零影响 | `test_web_deploy_ptrade_fix.py` 42+ 全绿 |

**V3 必检理由**：本缺陷正是「只看目录名不看内容」才被漏掉，
U-3 报告的误判也源于此——验收必须以内容标记为准。

---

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

## 8 送审点

1. 是否同意 **A+B 一并修**（同一函数、同语义，B 顺带消除 999 以上隐患）？
2. 是否同意 V3「内容标记」为必检项（而非只看目录名/数量）？
3. 修复后 U-3 场景 3 是否需连同「保留最近 5 版」重新出具完整读数再签认？
4. 本缺陷是否**扩入本批写域**（`deliver.py` 属转换内核，此前 §1.3 列为「不改内核」）？
   —— 若判「不扩入」，则本方案仅登记，待独立立项窗口实施。
