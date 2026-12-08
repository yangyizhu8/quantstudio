"""PyQt 解除按钮自动读 token —— 补充方案（短方案，走六步流水线②独立审核）

- 轮次：R-2/R-3 后续 · GUI 鉴权小修
- 日期：2026-12-08
- 依据：老师第 28 轮裁定（Q2.1-Q2.3）
- 状态：待独立审核

## 1 问题（实测证据）

PyQt「解除人工检查」按钮在启用鉴权的 Web 服务上必然 401。

| 层 | token 支持 | 证据 |
|---|---|---|
| `resolve_cli.call()` | 有 `token` 参数 | `resolve_cli.py:33`；`:43-44` 有值才加 `X-Web-Token` |
| CLI `main()` | 有 `--token` | `resolve_cli.py` add_argument |
| **GUI 解除按钮** | **无** | `deploy_tab.py:152-155` 调用未传 `token=`；5 个 QInputDialog 无 token 输入 |

实测复现（用户操作）：`解除被拒绝（HTTP 401）：UNAUTHORIZED 缺少或错误的 X-Web-Token`
同时 CLI 带 token 执行成功：`state: unconfirmed→err`、`manual_check: required→none`、`verdict=released`。

## 2 根因定性（老师第 28 轮）

**GUI 漏传 token 是缺陷。** 服务进程使用内存 token 是**既有设计**（项目约定轮换须停服务、重启生效）。
运行期「文件已换、实例仍用旧值」记为「运行期文件与实例凭证不一致」，不算缺陷；
若轮换入口允许误操作造成漂移，可另审在线轮换防护。本修沿用现有 token 生命周期。

## 3 设计（按老师 Q2.1 落点）

**凭证解析放共享 HTTP 客户端 `resolve_cli` 一侧，GUI 只负责触发与提示。**

### 3.1 新增实例绑定 + 只读凭证加载（`resolve_cli.py`）

> **老师第 29 轮追加 Q2.4**：只校验环回地址**不够** —— 同一台机器可有多个 Web 实例，
> 各用不同端口与数据根。必须按 **scheme + host + port** 三元组绑定实例与 token 路径，
> 校验通过后才读、才发。

```python
TOKEN_FILENAME = "web_session.token"          # 与 web/core/config.py 同名常量

#: 受信本机实例白名单（host 部分，复用服务端当前口径）
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


@dataclass(frozen=True)
class InstanceBinding:
    """受信配置中的一个 Web 实例与其凭证路径的绑定。"""
    scheme: str          # "http" / "https"
    host: str            # 127.0.0.1 / localhost / ::1
    port: int
    token_path: Path

    def matches(self, base_url: str) -> bool:
        """按 scheme+host+port 精确比对（端口必须相等，不允许缺省推断）。"""


def load_instance_token(bindings: Sequence[InstanceBinding],
                        base_url: str) -> tuple[str | None, str | None]:
    """按【实例绑定】只读加载 token。

    返回 (token, error_reason)：
      - (token, None)       读取成功
      - (None, "<原因>")    不可读/未绑定，调用方必须【停止提交，不发送任何请求】

    老师 Q2.4 硬约束：
      1. 先核对 GUI 选中的 scheme + host + port 是否命中受信 binding；
      2. 未命中 → (None, "该实例未在受信配置中绑定，拒绝自动读取凭证")；
      3. 命中 → 只读该 binding 的 token_path；不同实例绝不共用 token；
      4. 读取过程不创建、不轮换、不记录 token（不 print、不写日志）。
    """


def default_bindings() -> list[InstanceBinding]:
    """标准 fixture / 本机默认实例的绑定表。

    - 标准 fixture 服务：启动配置已确认共用数据根时，
      用 resolve_data_root() / TOKEN_FILENAME；
    - 自定义实例：从明确配置取路径（不在本函数内臆测）。
    """
```

**实例绑定判定**（fail-closed）：

| 情形 | 返回 |
|---|---|
| `base_url` 解析失败 | `(None, "服务地址无法解析")` |
| host 不在 `LOOPBACK_HOSTS` | `(None, "实例非本机，拒绝自动读取凭证")` |
| scheme+host+port 未命中任何 binding | `(None, "该实例未在受信配置中绑定，拒绝自动读取凭证")` |
| 命中但文件缺失 | `(None, "凭证文件不存在：<path>")` |
| 命中但文件为空 | `(None, "凭证文件为空：<path>")` |
| 命中但无读权限 | `(None, "凭证文件不可读：<path>")` |
| 命中且读取成功 | `(token, None)` |

### 3.1b 自动取密专用发送路径（老师第 29 轮追加）

**问题**：现有 `call()` 用通用 `urlopen()`，会**跟随重定向** —— 只加读取函数没落实「禁止跨源转发」。

**方案**：在同一共享客户端内新增本机专用发送路径，**复用现有请求构造**：

```python
def call_bound(bindings: Sequence[InstanceBinding], base_url: str, *,
               job_id: str, disposition: str, by: str, basis: str,
               before_snapshot_sha256: str, timeout: float = DEFAULT_TIMEOUT
               ) -> tuple[int, dict]:
    """自动取密模式专用：绑定实例 + 拒绝重定向 + 只发绑定 origin。

    与 call() 的差异仅两点：
      1. token 来自 load_instance_token(bindings, base_url)，不接受外部显式 token；
      2. 用【不跟随重定向】的 opener；任何 3xx 视为失败，凭证不转发到新地址。
    """
```

**拒绝重定向实现**：自定义 `HTTPRedirectHandler`，`redirect_request()` 返回 `None`，
使 3xx 变成 `HTTPError`，据此返回 `(0, {"error": {"code": "REDIRECT_REFUSED", ...}})`。

**保留兼容**：`call()` 与 CLI `--token` 行为**完全不变**（`call_bound` 是纯新增）。

### 3.2 GUI 改动（`deploy_tab.py`）

在 `_on_resolve_clicked` 调发送前插入（按老师 Q2.4 绑定校验）：

```python
from quantstudio.ptrade_deploy import resolve_cli

bindings = resolve_cli.default_bindings()
token, err = resolve_cli.load_instance_token(bindings, base.strip())
if err:
    QMessageBox.warning(self, "解除人工检查",
                        f"无法读取本机凭证：{err}\n已停止提交（不发送任何请求）。")
    return
status, payload = resolve_cli.call_bound(
    bindings, base.strip(), job_id=..., disposition="keep_and_fix",
    by=..., basis=..., before_snapshot_sha256=...)
```

**401 回显增强**（老师 Q2.2）：
```python
if status == 401:
    QMessageBox.warning(self, "解除人工检查",
        "鉴权失败（HTTP 401）：请核对所选实例与凭证来源。\n"
        "若发生过在线 token 改写，须按项目规定离线轮换并重启 Web 服务。")
```

### 3.3 保留兼容

- CLI `--token` 显式调用**继续可用**（`load_local_token` 只在 GUI 路径调用）
- 不改变 `call()` 签名与既有调用方

## 4 失败行为（老师 Q2.2 选 c）

| 情形 | 行为 |
|---|---|
| token 文件缺失 | 提示 + **不发送 POST** |
| token 文件为空 | 提示 + **不发送 POST** |
| 权限错误 | 提示 + **不发送 POST** |
| 实例来源不明（非本机/无法解析） | 提示 + **不发送 POST** |
| 读取成功但服务返回 401 | 提示核对实例与凭证来源；指向离线轮换 |
| 403 / 409 | **按原义回显**（生产只读 / 快照冲突），不改写 |

## 5 写域（最小）

| 文件 | 改动 |
|---|---|
| `quantstudio/ptrade_deploy/resolve_cli.py` | 新增 `TOKEN_FILENAME` + `load_local_token()`（纯新增，不改既有函数） |
| `quantstudio/gui/tabs/deploy_tab.py` | `_on_resolve_clicked` 插入凭证加载 + 401 提示增强 |
| `tests/test_resolve_token_load.py` | 新增验收用例 |

**不触碰**：`web/core/config.py`、`web/core/trust.py`、`resolve_cli.call()` 签名、任何 Web 服务端逻辑。

## 6 回退

纯新增函数 + GUI 分支插入；回退 = `git revert` 单提交，无数据/状态副作用。

## 7 验收（老师 Q2.3 五项 + Q2.4 追加两例）

| # | 判据 | 方法 |
|---|---|---|
| V1 | 经过**真实按钮回调**的 HTTP 200 + 前像 | PyQt offscreen：建真实 DeployTab，给输入框与确认弹窗提供测试值，触发真实 `resolve_btn.click()`；断言 200、`resolution.verdict=released`、`manual_check=none`、前像文件存在。环境无法跑 PyQt 时由主人补一次真实点击 |
| V2 | 凭证不可读时**零 POST** | 删除/清空 token 文件；断言服务端**零请求** |
| V3 | 错误 token → **401** | 传入伪造 token |
| V4 | 快照冲突 → **409** | 用过期 SHA |
| V5 | **旧 CLI `--token` 调用**行为不变 | `call()` 与 CLI 路径复跑 |
| **V6** | **未绑定的本机端口 → 零 POST**（老师 Q2.4 追加） | 填一个监听但未绑定的本机端口；断言零请求 |
| **V7** | **遇到重定向时凭证未被转发**（老师 Q2.4 追加） | 起一个返回 302 的服务；断言 `REDIRECT_REFUSED` 且目标未收到 `X-Web-Token` |

## 7b 历史 103 的认定（老师第 29 轮裁定，Q0.1/Q0.2）

**纠正我的错误**：`tests/test_web_deploy_ptrade.py` **确实存在过**，不是记错。

证据（本 worktree 内可查）：

- `docs/evidence/web-agent/n23-review-fix-20261125/P3-FIX-PLAN-v5.md:68`
  `| 6 | tests/test_web_deploy_ptrade.py | 6,205 | d675afcce688fdf0d8af98f551845bf2e6c062fb63198a3b16a06418f112cf5a | 仅 L74、L98 两行 |`
- 同文件 L70：「**新增 4 件（全部在锚外，实测均不存在）**」→ 该文件被 `test_web_deploy_ptrade_fix.py` 取代

**结论与口径**：

- P3 原始 **4 passed** 来自 `test_web_deploy_ptrade.py`（历史文件，当前基线已不存在）
- 当前基线 `test_web_deploy_ptrade_fix.py` = **42 collected**（其中 4 条 D5 为 setup ERROR）
- **那 4 条 D5 已含在 42 里，不得再加一次**（老师明确纠正的重复计数）
- 本批记录写：`99 collected = 95 passed + 4 setup ERROR`（三文件）
- 历史四例继续从本机 P3 锚按 SHA 找回，**取回前记为「待复跑」**，不计入已通过

`git log --all` 查不到该路径，只能说明当前可达提交里没有，**无法否定本机验收副本与归档锚**。

## 8 知识反哺

- R1：本轮为「框架层小修 + 鉴权语义」，检索面 `knowledge/**` 未见对应条目 → 记 `[无命中]`（具体检索面见实施提交说明）
- R4：验收后按族沉淀「GUI 与 CLI 凭证路径不对等」条目

## 9 待裁/待审

1. 本方案是否可进第②步独立审核
2. `resolve_data_root()` 在 GUI 进程内是否始终可用（GUI 与 Web 服务可能配置不同数据根）——
   若 GUI 侧 `QUANTSTUDIO_DATA_ROOT` 与目标服务不一致，读到的 token 必然错，
   此时应提示「凭证来源与所选实例不匹配」。**此点在 V1 验收中一并覆盖。**
