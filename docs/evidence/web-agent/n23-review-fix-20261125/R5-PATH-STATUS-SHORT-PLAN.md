# R-5 短方案 · `PATH_*` 状态码改为取 `ERROR_MAP` 权威值

- 立项号：R-5（`P3-FIX-PLAN-v8.md` §14.5 登记，用户 2026-12-06 裁定「另案收敛」）
- 起草：2026-12-08
- 判型：**纯恢复型**（让实际状态码回到 `ERROR_MAP` 既有契约，不新增能力）
- 基线：候选 `d9a91e2a8dd4a32f7499b8ddcd182944a055a946`

---

## 1 问题（已实测，非推断）

`quantstudio/web/services/ptrade_deploy_svc.py:135`：

```python
status=403 if exc.code.startswith("PATH_") else 422,
```

把**所有** `PATH_*` 一律映射 403，而 `quantstudio/core/job_contract.py:38-61`
的 `ERROR_MAP` 是权威契约，实际定义是：

| 错误码 | ERROR_MAP 权威值 | 现实现返回值 | 偏差 |
|---|---|---|---|
| `PATH_OUTSIDE_ALLOWED` | **403**（job_contract.py:58） | 403 | 无 |
| `PATH_SUFFIX` | **422**（job_contract.py:60） | **403** | **偏差** |
| `PATH_NOT_FOUND` | **404**（job_contract.py:61） | **403** | **偏差** |

⇒ 两个错误码被错误地回答成 403（"生产只读"语义），而它们本应是
422（参数非法）与 404（路径不存在）。调用方据 403 会误判为权限问题。

**影响面**：仅 PTrade 部署建单路径的 `PathPolicyError` 出口。
`P3-FIX-PLAN-v8.md` §14.5 明确：「本批测试仅锁定『PTrade 路径当前行为保持』，
**不得推广到其他接口**」。

---

## 2 方案

### 2.1 改法（一处）

**文件**：`quantstudio/web/services/ptrade_deploy_svc.py`
**位置**：L135
**改前**：

```python
status=403 if exc.code.startswith("PATH_") else 422,
```

**改后**：

```python
status=http_status(exc.code),
```

**前置**：文件顶部补 `from quantstudio.core.job_contract import http_status`
（模块尚未导入该符号——已核；`path_policy` 已导入但 `http_status` 未导）。

### 2.2 为什么复用 `http_status()` 而不是硬编码映射

`http_status()`（`job_contract.py:76-77`）：

```python
def http_status(code: str) -> int:
    return ERROR_MAP.get(str(code), ERROR_MAP["KERNEL_ERROR"])[0]
```

- **单一事实源**：状态码只在 `ERROR_MAP` 定义一次，避免第二处硬编码再次漂移；
- **未知码有既定回退**：落到 `KERNEL_ERROR` 的状态码（不抛 KeyError，
  不改异常类型），因此对契约表外的错误码行为与被替换掉的 `else 422`
  相比是**显式契约**而非隐式默认；
- **三端对等**：`cli_exit()`／`gui_label()` 同源于 `ERROR_MAP`，
  Web 侧取 `http_status()` 后三端读同一张表。

### 2.3 明确不做

- 不改 `ERROR_MAP` 本身（权威表）；
- 不改 `path_policy.py` 的抛码逻辑；
- 不改 QMT 侧或其他服务的 `PATH_*` 出口（§14.5 已限定不得推广）；
- 不改 `production_readonly` 语义（403 另有出口，不受本次影响）。

---

## 3 验收判据

| # | 判据 | 方式 |
|---|---|---|
| V1 | `PATH_SUFFIX` → HTTP **422** | 真实建单（后缀非 `.py`）断言响应码 |
| V2 | `PATH_NOT_FOUND` → HTTP **404** | 真实建单（来源文件不存在）断言响应码 |
| V3 | `PATH_OUTSIDE_ALLOWED` → HTTP **403**（**保持**） | 反向断言，防修好一个坏一个 |
| V4 | 错误响应体仍含 `code`／`message`／`detail` | 核对既有错误响应体形态不变 |
| V5 | 既有测试零衰减 | 12 套件全绿（当前 192 passed） |

**反向对照必需**：V3 是本次改动的护栏——若只验 422/404 而不验 403 未变，
就可能把「生产只读」的 403 一并改坏。老师第 35 轮明确要求「同时核对既有错误响应体」。

---

## 4 回退

单行改动。回退＝恢复 L135 原表达式并移除 import，`git diff` 逐位可核。

---

## 5.1 第②步独立审核裁定（2026-12-08，已通过）

> 老师按本方案与固定基线 `0fa45110` 核对了建单服务、错误码契约及 Web 响应结构。
> 本地候选 `d9a91e2a` 的最终差异留到阶段④核对。

| # | 裁定项 | 结论 |
|---|---|---|
| 1 | 映射与回退 | **直接复用 `http_status(exc.code)`**。接受未知码按 `KERNEL_ERROR` 回退到 HTTP **500**，响应体保留**原始错误码**。须增加一条注入未知 `PathPolicyError` 的测试锁定该行为。 |
| 2 | 写域 | 生产代码限于 PTrade `create()` 捕获 `PathPolicyError` 的分支及所需导入。**QMT、其他服务和共享契约维持现状**。 |
| 3 | V3 | **必检**。根外 `.py` 应返回 **403 / `PATH_OUTSIDE_ALLOWED`**。「生产只读」走**路由独立**的 403 / `FORBIDDEN` 分支，由对应回归覆盖。 |
| 4 | 测试落点 | 新增 `tests/test_r5_path_status.py`，**保持历史 103 的节点口径**。用 `TestClient` 走实际建单路由，V1–V3 使用**真实路径**判定。 |
| — | Q10 | **确认**。U-2 可在 `d9a91e2a` 上取证；R-5 可基于同一候选继续并独立提交。短方案与本次审核已完成①②。最终候选上复跑原 12 套件和 R-5 新用例，阶段④验收、用户确认后再双仓推送。 |

### 5.1.1 用例构造细则（老师指定）

- **V1**：用允许根内**已存在的错误后缀文件**（后缀非 `.py`）；
- **V2**：用允许根内**缺失的 `.py`**；
- **每条请求必须带齐鉴权与确认字段**（`X-Web-Token` + `X-Confirm: true`）；
- **每条同时断言**：HTTP 状态码、`error.code`、`error.message`、`error.detail`、`error.trace_id`。

### 5.1.2 新增用例（第 5 条，锁定未知码回退）

- **V6**：注入未知 `PathPolicyError`（如 `PATH_WEIRD_UNKNOWN`）→ 断言
  HTTP **500**，且响应体 `error.code` 保留**原始错误码**（不得被改写成 `KERNEL_ERROR`）。

---

## 6 知识反哺检索留痕（铁律 21/22 · R1）

知识反哺：[无命中] `knowledge/**` 未检索到 `PATH_*` 状态码映射／`ERROR_MAP` 消费方相关条目，2026-12-08

---

## 5.2 送审核点（2026-12-08 已通过，裁定见 §5.1）

1. **`http_status()` vs 显式三元**：是否同意复用 `http_status()`
   （含其 `KERNEL_ERROR` 回退）而非写 `{"PATH_SUFFIX": 422, "PATH_NOT_FOUND": 404}.get(...)`？
   我方倾向复用——单一事实源，且未知码行为显式化。
2. **范围**：是否确认仅改 PTrade 部署建单一处，不推广到 QMT 与其他服务？
3. **V3 反向对照**是否认可为门禁必检项？
4. **是否需补测试文件**：建议新增 `tests/test_r5_path_status.py`（3~5 例），
   还是并入既有 `tests/test_web_deploy_ptrade_fix.py`？我方倾向单列，
   便于日后按立项号追溯。
