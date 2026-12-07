# P4 三端 parity 实测记录

> 依据：`P4-IMPL-PLAN-v1.md` v2 §7「三端 parity 分层判据」
> 目的：补齐 P4 实施报告中「未覆盖 #3」——三端 parity 只落了判据、未执行比对
> 采样：2026-12-07 20:27–20:35（Asia/Shanghai）

## 1 三端的准确含义

| 端 | 实际执行路径 | 是否启图形界面 |
|---|---|---|
| **CLI** | `python -m quantstudio.delivery.cli verify --import-dir <包> --json`（子进程） | 否 |
| **GUI** | 复刻 `DeliveryVerifyWorker.run()`：主进程内 `verify_bundle(...)` | **否**（按边界不启动 PyQt） |
| **Web** | `POST /api/deliveries/verify` → 子进程 `delivery_child` → `GET .../report`（真实 HTTP） | 否 |

> **诚实边界**：GUI 端是**复刻 worker 的取数与 emit 字段**，不是启动真实 PyQt 窗口点击。
> 它证明的是「GUI 调用的内核函数与另两端是同一个」，**不证明**按钮点击链路。

## 2 测试对象（真实数据，非伪造）

| 项 | 值 |
|---|---|
| 包目录 | `%TEMP%\qs-parity-bundle-202753` |
| 来源 | 复制**真实** `data/qfq_aux_mcp_gen1.db`（53,248 B） |
| 文件 SHA-256 | `8f546c10e1734affe3b11fe26ee303b56c25f5c40ae91712c7cdc365702295f7` |
| manifest | 两版：v1（仅 schema 骨架）／v2（补齐 `main_db`/`qfq`/`table_set`/`tables`/`self_check`/`export`） |

**为什么不用 `export` 生成真包**：`export` 会取写锁（`snapshot_lock.acquire_write_lock`），而 daemon 正在运行（pid 29000）。按铁律 19（daemon 占用纪律）不得为验证而争锁。因此改为**只读复制真实小库**。

**为什么主库（66 GB）不参与**：`quantstudio.db` 66 GB、`qfq_aux.db` 13 GB，复制不现实。小库足以驱动内核的 manifest／白名单／table_set 判据。

## 3 比对结果（分层判据）

### 3.1 语义字段（必须一致）

| 字段 | CLI | WEB | GUI | 判定 |
|---|---|---|---|---|
| `ok` | False | False | False | **OK** |
| `exit_code` | 4 | 4 | 4 | **OK** |
| `failure_kind` | `1_package` | `1_package` | `1_package` | **OK** |
| `manifest_schema_version` | 1 | 1 | 1 | **OK** |
| `files_checked` | 0 | 0 | 0 | **OK** |

### 3.2 集合字段（排序后比较）

| 字段 | CLI | WEB | GUI | 判定 |
|---|---|---|---|---|
| `reasons` | 1 | 1 | 1 | **OK** |
| `warnings` | 0 | 0 | 0 | **OK** |

### 3.3 交付对象身份路径（不可忽略）

| 端 | 包目录尾名 |
|---|---|
| CLI | `qs-parity-bundle-202753` |
| WEB | `qs-parity-bundle-202753` |
| GUI | `qs-parity-bundle-202753` |

判定 **OK**；Web 侧 `package_dir` 已按 `scrub_report` 脱敏（`/Users/***/`），**仅环境前缀被遮蔽，交付对象身份保留**——这正是审阅席第 18 轮 R5 强调的点。

### 3.4 执行元数据（排除，仅验存在）

`elapsed_sec`／`route`／`tables`／`table_set`／`state_counts`／`attention`／`subcommand`／`package_dir`：三端存在性符合预期（`route` 仅 Web 有，属其自身上下文）。

### 3.5 总判定

```
PARITY_RESULT: PASS  端=['CLI', 'WEB', 'GUI']
exit = 0
```

**两个不同深度的包各跑一轮，均 PASS**：
- 包 A（manifest 仅骨架）→ 内核报「缺必填字段 ×8 ＋ 缺白名单文件 ×2」；
- 包 B（补齐字段）→ 内核报「缺白名单文件 ＋ `table_set.rule` 不匹配」。

**两轮都 PASS 的意义**：证明三端一致不只是对「第一层错误」一致，而是**同一内核判据在不同深度上的一致**。

## 4 本轮实测发现的问题

### 4.1 路由注册漏写（真实缺陷，已修）

**现象**：真实 HTTP 打 `/api/deliveries/info` 返回 **404**，`POST /verify` 返回 **405**。

**根因**：`quantstudio/web/app.py` 只加了 `from .api import delivery as delivery_api` 与
`app.state.delivery_manager = DeliveryManager(...)`，**`app.include_router(delivery_api.router)` 没写进文件**。
（首次 edit 添加的行缺少 4 空格函数内缩进，被后续修正覆盖。）

**为什么 25 例契约测试没抓到**：测试全部在**服务层**（`DeliveryManager`）打，
没有一例经过 FastAPI 路由。**路由未注册时服务层照样全绿。**

**修复**：补 `    app.include_router(delivery_api.router)`（函数内、4 空格缩进），
并实测 `/api/deliveries/info` 返回 200 且 `verify_available=true`。

> 教训与 P3 同族：**派生层/服务层测试通过 ≠ 端到端可打**。真实 HTTP 才暴露。

### 4.2 「乱码」是观察工具误报（非产品缺陷）

PowerShell `Invoke-WebRequest` 按 GBK 解码响应，导致中文显示为 `äº¤ä»åŒ…`。
**直接读磁盘报告字节**确认为正确 UTF-8（`交付包不完整或已损坏，请重新获取`），
用 Python `urllib` + 显式 `utf-8` 解码亦正确。**产品端无编码缺陷**，记录以免日后误判。

### 4.3 `exit_code` 位置差异（CLI 信封层 vs 内核）

CLI 把 `exit_code` 放在**外层信封**（`{ok, exit_code, subcommand, result}`），内核 `result` 内没有；
Web 侧重报告自带 `exit_code`。首轮比对因此产出**假差异**（CLI=None vs WEB=4）。
比对脚本已在 `run_cli()` 归一化位置，并注明理由。

## 5 证据强度

**能证明**：
1. 同一交付包、同一内核版本下，CLI／GUI-worker／Web 三端产出的**语义读数与集合读数逐项一致**；
2. Web 端的 `scrub` 未破坏交付对象身份路径；
3. 三端一致性在**两个不同失败深度**上都成立；
4. 真实 HTTP 链路（含子进程、锁目录重定向、报告落盘与读取）可跑通。

**不能证明**：
1. 真实 PyQt 窗口的按钮点击链路（未启 GUI）；
2. **通过（`ok=true`）路径**的三端一致——本轮两个包都是失败包，**没有一份真实完整交付包**；
3. 真实完整交付包下的 `tables`／`state_counts` 等深层读数一致；
4. 并发或长时运行下的 parity。

> 第 2／3 条是本轮**最大缺口**：需要一份真实的、通过校验的交付包。
> 生成它必须 `export`（取写锁），与 daemon 在跑冲突，须另开维护窗并获授权。

## 6 复现命令

```powershell
# GUI/CLI/Web 三端比对（需先起隔离后端并取 token）
python webapp/tools/parity_delivery.py `
  --bundle "<包目录>" `
  --base-url http://127.0.0.1:8301 `
  --token <token> `
  --job-id <web 作业 ID> `
  --with-gui
```

退出码：`0`=PASS，`1`=有差异。
