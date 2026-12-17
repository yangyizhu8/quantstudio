# `RFP-M2-006`（`M2-S5` / `OI-04` / `T6`）：`import_kernel.py` 安装模式预存文件备份修复（解除 `REG-J3-03` 阻塞）技术方案

| 属性 | 值 |
|---|---|
| 文档版本 | `v1.1`（响应 `2026-12-17 01:40` Step ② 有条件通过，闭合 `C6`，无需重走 Step ②，待进入 Step ③） |
| 提案编号 | `RFP-M2-006`（对应 `spec.md v1.0 ACTIVE §6.1 / §7 / §8 M2`、台账 `OI-04`、移交任务 `T6`） |
| 流程阶段 | **Step ① 书面方案 `v1.1` 定稿（零代码改动、零暂存、零提交，可入 Step ③ 隔离 LF 实施）** |
| 上位基线 | [`spec.md`](file:///D:/miniQMT策略实盘/docs/qs-convert-chain-three-end-unified-20261212/spec.md) `v1.0 ACTIVE`、`T6-J3-IMPORT-KERNEL-INSTALL-BACKUP-PLAN-20261209.md`、用户批复 `D5`（送第 ② 步独立审核） |
| 主仓基点 | `ade7024b9be16a969d4b73211187fe3a4cbb61d7`（`RFP-M2-004` Step ⑤ 批 A 合入后本地 `main`） |
| 目标生产文件 | 仅 [`quantstudio/delivery/import_kernel.py`](file:///D:/miniQMT策略实盘/QuantStudio/quantstudio/delivery/import_kernel.py)（当前主仓跟踪状态干净，共 `672` 行） |
| 归属与日期 | 节点 24（Web 页面和三端一致专属会话） / `2026-12-17`（北京时间） |

> **铁律 20 保温态强制声明（必须保留）**：本方案及后续 `M2-S5` 实施范围**仅限 Python 侧交付导入内核（`quantstudio/delivery/import_kernel.py`）与隔离测试**，不含任何 `.rs` 文件或 Python↔Rust 语义对齐工作。项目铁律 20 当前处于保温状态（仅部分落地），**`M2-S5` 不承担铁律 20 落地义务，任何后续报告亦严禁宣称已满足铁律 20**。

---

## 修订记录（`v1.0 → v1.1`）

| 审核条件 | 审核指摘摘要 | `v1.1` 闭合落点 |
|---|---|---|
| **`C6`** | `same_volume(root, root)` 恒返回 `True` 且当前备份目录固定在 `data_root` 内，「跨卷计入 `preexisting_bytes`」不是当前实际运行路径 | `§三 改动 1` 明确标示透传 `same_vol` 仅为防御性预留（当前恒同卷 `True`）；`§四 T6-V6` 明确标明跨卷公式断言通过 `monkeypatch` 将 `P.same_volume` 桩置为 `False` 的单测验证 |

---

## 一、铁律 18 纯增益判型与铁律 21/22 知识反哺检索留痕（`R1`）

### 1.1 铁律 18 前置三审计与判型声明

1. **是否影响其他功能**：否——纯空目录安装路径（`data_root` 无任何 `WHITELIST` 预存文件）100% 保持原行为（`backup={"dir": None, "bytes": 0, "method": "none"}`，不建空备份目录）；`update` 与 `repair` 模式执行路径零变化；CLI（`qs-deliver import`）、PyQt（`delivery_tab`）与 Web（`delivery_svc`）共用同一 `import_kernel.import_bundle`，自动三端受益；
2. **是否影响回测性能**：否——`import_kernel.py` 属交付包离线导入模块，不参与回测主循环；
3. **是否影响回测精度**：否——不修改任何行情、复权或因子数据逻辑。
- **修复判型**：**数据修正／资产安全保护增强型（纯安全增益）**——消除「安装模式下因 `quantstudio.db` 缺失而被跳过备份，导致既存在 `WHITELIST` 同名预存文件被覆写并在回滚时误删」的数据丢失缺陷。

### 1.2 知识反哺检索留痕（`R1`）

- `知识反哺：[命中] 03-写前快照 / 18-纯增益审计（knowledge/iron-rules/，2026-12-17）—— 按纯增益三审计定型；回退严格用按路径 git revert`
- `知识反哺：[命中] T6-J3-IMPORT-KERNEL-INSTALL-BACKUP-PLAN-20261209.md（r23-handover-three-end，2026-12-09）—— 复核空间计算、⑥ BACKUP 分支与 _rollback 删除逻辑；结合主仓已入库的 REG-J3-07 _make_backup_dir 递增防撞机制（import_kernel.py:200-224）完成最新基线适配`
- `知识反哺：[无命中] knowledge/db 与 knowledge/ops（域：delivery install_preserve，2026-12-17）—— 主仓 knowledge/ 下无独立交付安装备份条目，待本轮验收沉淀`

---

## 二、主仓现行代码精确锚点与缺陷机理（`ade7024b` 实测）

基于对主仓 [`quantstudio/delivery/import_kernel.py`](file:///D:/miniQMT策略实盘/QuantStudio/quantstudio/delivery/import_kernel.py)（`672` 行）与 [`quantstudio/delivery/probe.py`](file:///D:/miniQMT策略实盘/QuantStudio/quantstudio/delivery/probe.py)（`306` 行）逐行核对：

1. **模式判定仅看主库（`import_kernel.py:184-195` `detect_mode`）**：
   - `main = Path(data_root) / "quantstudio.db"`，只要 `not main.exists()` 即返回 `"install"`，即使 `data_root` 内已预存 `WHITELIST` 其他成员（`qfq_aux.db`、`qfq_aux_mcp_gen1.db` 等）。
2. **空间门槛对安装模式硬写 `0` 备份与 `same_volume=True`（`import_kernel.py:481-486` 与 `probe.py:139-142`）**：
   - 现行代码（L483–485）：
     ```python
     same_vol = P.same_volume(root, root)
     required = P.required_import_bytes(bundle_bytes, same_volume=True,
                                        backup_bytes=0 if mode == "install" else bundle_bytes)
     ```
   - 其中既未将实测 `same_vol` 变量传入 `same_volume=`，又对 `mode == "install"` 一律传入 `backup_bytes=0`。
3. **`⑥ BACKUP` 分支按 `mode != "install"` 一刀切跳过（`import_kernel.py:526-555`）**：
   - 现行 L528：`if mode != "install":` 调用 `_backup(...)`；
   - 否则进入 L540–555 `else:` 分支，将 `WHITELIST` 全部条目设为 `backup_name=None` 且全部写入 `journal.created_files = list(WHITELIST)`。
4. **资产丢失闭环机制**：
   - `_overwrite()`（L318–323）通过 `os.replace(tmp, target)` 直接覆盖预存的同名 `qfq_aux.db` / `qfq_aux_mcp_gen1.db`；
   - 一旦覆盖或后续环节失败进入 `_rollback()`（L331–357），L346–347 依据 `elif item.backup_name is None and target.exists(): target.unlink(missing_ok=True)` **直接删除了原本就已经存在于 `data_root` 的预存文件**！
   - 即使导入成功，L585 因 `f.target_name in journal.created_files` 而将预存文件错误汇报为 `"action": "created"` 而非 `"replaced"`，且未留任何备份原件。
5. **`ade7024b` 新基线已包含 `_make_backup_dir` 防撞能力（`import_kernel.py:197-224`）**：
   - 主仓在 `0de11b54`（`OI-21` / `REG-J3-07`）后已具备同秒不覆写既有备份目录的 `_make_backup_dir(data_root, stamp)`，可被 `_backup()`（L235）直接安全复用。

---

## 三、最小完整改动设计（唯一生产文件 `import_kernel.py` 两处修改）

严格限定仅修改 [`quantstudio/delivery/import_kernel.py`](file:///D:/miniQMT策略实盘/QuantStudio/quantstudio/delivery/import_kernel.py)（不改 `detect_mode` 语义、不改 `journal` 字段 schema、不改 `_rollback`、不改 `recover_journal`）：

### 改动 1：安装模式真实预存字节统计与 `same_vol` 透传（L481–486）

```python
    bundle_bytes = sum(int(f["bytes"]) for f in manifest_doc.get("files", []))
    same_vol = P.same_volume(root, root)
    if mode == "install":
        preexisting_bytes = sum(
            (root / name).stat().st_size
            for name in WHITELIST
            if (root / name).exists()
        )
    else:
        preexisting_bytes = bundle_bytes
    required = P.required_import_bytes(
        bundle_bytes, same_volume=same_vol, backup_bytes=preexisting_bytes
    )
```

- **防御性预留说明（`C6`）**：现行 `_backup()`（L235）固定将 `backup_dir` 建于 `data_root` 下，`P.same_volume(root, root)` 与 `P.same_volume(root, backup_dir)` 在当前运行态均恒返回 `True`，因此「跨卷计入 `preexisting_bytes`」**并非当前运行态实际触发路径**。此处将硬编码 `same_volume=True` 改为透传实测 `same_vol` 与 `preexisting_bytes`，系为保持 `import_kernel.py` 与 `P.required_import_bytes` 接口语义一致性及未来支持独立跨卷备份目录而设的**防御性预留**。

### 改动 2：`⑥ BACKUP` 分支统一检测预存文件存在性（L526–556）

```python
        # ⑥ BACKUP（安装模式仅在 data_root 完全无 WHITELIST 预存件时跳过）
        backup_info: Dict = {"dir": None, "bytes": 0, "method": "none"}
        has_preexisting = any((root / name).exists() for name in WHITELIST)
        if mode != "install" or has_preexisting:
            _backup(
                data_root=root, journal=journal, mode=mode,
                manifest_doc=manifest_doc, progress=progress, warnings=result.warnings,
            )
            backup_dir = Path(journal.backup_dir)
            backup_bytes = sum(
                f.stat().st_size
                for f in backup_dir.glob("*")
                if f.is_file() and f.name != RESTORE_README_NAME
            )
            backup_info = {
                "dir": str(backup_dir),
                "bytes": backup_bytes,
                "method": "rename" if P.same_volume(root, backup_dir) else "copy",
            }
        else:
            # 纯空安装（无任何 WHITELIST 预存件）：不建空备份目录，全部登记为本次创建
            ...
```

### 改动后逐场景核对表

| 场景 | `mode` | 预存白名单文件 | `⑥ BACKUP` 行为 | 成功结果 | 失败 `_rollback()` 结果 |
|---|---|---|---|---|---|
| 纯空安装（`test_sc007`） | `"install"` | 无（`has_preexisting=False`） | 不建空备份目录，3 件进 `created_files` | `backup={"dir": None, ...}`，3 件 `"created"` | 仅删除本次新建件，保留原有非白名单目录（`snapshots`/`.gitkeep`） |
| 含预存件安装（如已有 `qfq_aux.db`） | `"install"` | 部分存在（`has_preexisting=True`） | 调用 `_backup()`：预存件同卷 `os.replace` 移入 `backup_import_<stamp>/` 并置 `backup_name=name`；缺失的 `quantstudio.db` 置 `backup_name=None` 并进 `created_files` | 备份目录保存逐字节原件 + `RESTORE_README.txt`；预存件记 `"replaced"`，`quantstudio.db` 记 `"created"` | **预存件从备份目录逐字节还原，本次新建的 `quantstudio.db` 被 `unlink` 删除**（`Exit.ROLLED_BACK`） |
| `update` / `repair` | 非 `"install"` | 按既有逻辑 | 原样调用 `_backup()`（零改动） | 原样 | 原样 |

---

## 四、主仓未跟踪文件盲区防控与测试设计

### 4.1 主仓未跟踪文件排查结果（`R27 Step 0` 制度）

`2026-12-17` 实测主仓 `quantstudio/delivery/` 与 `tests/test_delivery*` 状态：
- `quantstudio/delivery/` 全目录已跟踪且工作树干净；
- `tests/` 下存在 2 个未跟踪测试文件：`?? tests/test_delivery_backup_dir_collision.py`（`7,858 B`）与 `?? tests/test_delivery_install_preserve.py`（`35,225 B`），均为他线资产，**本方案明确零修改、零夹带该两文件**；
- 另知悉（来自 `2026-12-15` 卡 01 释放知会）：J3 卡相关 `test_delivery_stats.py` 静态行数阈值（原 `146`/`291` 行）已因新增用例过期，留待 J3 卡或交付线统一刷新，不混入 `M2-S5` 单批改动。

### 4.2 新增专项验证测试文件：`tests/test_m2_s5_import_kernel_install_backup.py`（隔离 `tmp_path` 运行，不碰生产 `DATA_ROOT`）

| 用例编号 | 场景与前置条件 | 修前基点 `ade7024b` 预期 | 修后硬断言 |
|---|---|---|---|
| **`T6-V1`** | 纯空安装（无 `WHITELIST` 文件，含 `.gitkeep`） | 基线通过（须防退化） | `result.ok is True`、`result.mode == "install"`、`result.backup == {"dir": None, "bytes": 0, "method": "none"}`、无 `backup_import_*` 目录、3 件均 `action == "created"` |
| **`T6-V2`** | 安装模式含预存 `qfq_aux.db`（成功路径） | **修前必红**（`backup["dir"] is None` 且错标 `"created"`） | `result.ok is True`、`result.mode == "install"`、`result.backup["dir"]` 存在且含 `RESTORE_README.txt` 与预存 `qfq_aux.db` 原件（SHA-256 与前像一致）、`qfq_aux.db` 记 `"replaced"` 而 `quantstudio.db` 记 `"created"`、新库与包内一致 |
| **`T6-V3`** | 安装模式含预存 `qfq_aux.db`（`_hook_after_replace` 注入覆盖失败触发回滚） | **修前必红**（预存 `qfq_aux.db` 被 `_rollback` `unlink` 永久删除） | `result.ok is False`、`result.exit_code == Exit.ROLLED_BACK`、`result.rollback_ok is True`、预存 `qfq_aux.db` 逐字节还原至 `data_root`（`SHA-256 == before`），且本次新建的 `quantstudio.db` 已被清理（`exists() is False`） |
| **`T6-V4`** | 回归既有 `update` / `repair` / `journal` / `rollback` 测试集 | 基线通过（须防退化） | 在临时隔离根跑 `tests/test_delivery_import.py` + `tests/test_delivery_journal.py` + `tests/test_delivery_rollback.py` 全部 `0 failed, 0 errors` |
| **`T6-V5`** | `dry_run=True` 含预存 `qfq_aux.db` | 基线通过（须防退化） | `result.ok is True`、零创建 `backup_import_*` 目录、预存 `qfq_aux.db` 字节零修改 |
| **`T6-V6`** | 安装模式预存件同卷 `inode` 保护 + 同秒撞名联动 `REG-J3-07` + 跨卷空间公式分支（`monkeypatch` 桩测，`C6`） | **修前必红**（未进 `_backup` 且空间恒传 `0`） | 验证同卷备份文件 `st_ino == before_ino`、同秒连续两次带预存件安装分别建 `backup_import_<stamp>` 与 `<stamp>_1`；通过 **`monkeypatch` 将 `P.same_volume` 桩置为 `False`** 验证跨卷分支调用 `required_import_bytes` 时正确计入 `preexisting_bytes` |

---

## 五、与 J3 的关系、明确不做清单与回退方案

1. **与 J3（`REG-J3-03`）关系**：本方案仅补齐 `import_kernel.py` 安装模式预存备份这一技术前置；**J3 本身进入实施（③）仍须另行完成 K8 独立复核并取得用户批准**，不在本批越界改写 J3 相关测试或 UI。
2. **明确不做清单**：
   - 不修改 `quantstudio/delivery/stats.py`、`quantstudio/delivery/verify.py`、`quantstudio/delivery/journal.py`、`quantstudio/delivery/probe.py`、`quantstudio/delivery/cli.py`；
   - 不修改 `recover_journal()` 状态机与 `REG-J3-04` 边界；
   - 不修改主仓未跟踪 `tests/test_delivery_install_preserve.py` 与 `tests/test_delivery_backup_dir_collision.py`，不改动 `tests/test_delivery_import.py` / `tests/test_delivery_stats.py`；
   - 不触碰策略源码、Rust 代码、`pyproject.toml` 与交易仓。
3. **回退方案**：唯一生产文件改动仅限 `quantstudio/delivery/import_kernel.py` 两处连续分支，一旦出现任何回归，按单路径定向 `git revert <m2_s5_commit>` 即可 100% 无损回退。
