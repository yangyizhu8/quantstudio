# J3 · delivery import L3 确认缺陷 · 独立小方案

**Date**: 2026-11-27（v6）；v1–v5 见 §10 修订记录
**状态**: `DESIGN_ONLY · READ-ONLY · C20_ALIGNED_TO_REG_J3_03`
**版本**: **v7（2026-12-02：仅把 C12 的「零新改动」基准改为「获准且重新钉住的当次写前在位字节」，回退/读回同界，不以干净 HEAD 为前提；经发件箱 214 §4 静态核收 C12 两处补正，候选全 SHA `581b3b222ac8988221ec0c1c5944c7722c141d95cb82264030150e9a2bb9d3b0`；v6 以下文字未改）**
**上一版**: **v6（2026-11-27：按 REG-J3-03 独审通过后的用户裁定对齐——原「安装模式不做备份」的文案、用例 C20 与登记项改为「安装模式下已存在的同名文件同样先移入备份」；4 处「读码所见，未复现」标签按 R5 隔离回归实测覆盖后更正；v5＝非交互矩阵与 §2.9 逐种表；v4＝Codex 复核六项退修落实；v3＝规范文档同步白名单与 T-C 归属；v2＝裁定落实版 K1–K6；v1＝初稿）**
**判型**: **新增检测型**（确认闸门从「无」到「有」，属能力新增；内核零改动 ⇒ 不构成行为漂移）
**依据**: 用户工作令「J3：delivery import L3 缺陷独立小方案」＋ `AGENTS.md` 铁律 01（六步流水线①）／18（纯增益审计）／21/22（知识反哺）；2026-11-24 批量裁定 J3-R1～R4＝A（附加 K1–K8）；总调度 2026-11-25 退修指示与复核件 `docs/handoff/dispatch-work-package-review-20261125-8509527b/N23-J3-review.json`（sha `74d38f44…59e6bb`）

**本版只修订方案，不改码。** 实施须待 Codex 复核（针对 v5）＋ 用户批准后进入六步流水线③（K8）。
**修订依据**: `docs/handoff/dispatch-batch-20261125-04b14239-instruction-addendum.md` 第 2 项（2026-11-25）。
被复核的 v3 原件（`delivery-import-l3-20261124/DESIGN.md`，sha `de84383a…5b59d3`）保持不动，本件另存为新路径。v4 原件（`n23-review-fix-20261125/J3-DESIGN-v4.md`，sha `926f18d4…31f07`）、v5 原件（`n23-review-fix-20261125/J3-DESIGN-v5.md`，sha `f93bb42a…6e8b`，56,056 B，已送独审）同样不动，v6 另存。

---

## 0A 复核关闭表（N23-J3-review.json）

| 发现 | 复核所指 | 本轮实读确认 | v4 落点 | 用例 |
|---|---|---|---|---|
| J3-1 | 演练的副作用和 `--yes` 组合 | `import_kernel.py:423`（陈锁自愈）与 `:433`（目录写探测）先于 `:450` 的演练返回；`winenv.py:31–34` 建目录并创建/删除临时文件。v3 把 `--yes` 检查嵌在非演练分支内 | §2.2、§2.3、§2.5、§7.1 | C5、C17、C18 |
| J3-2 | 既有集和新增用例计数 | `tests/test_delivery_cli_commands.py:57–58`（非交互真跑导入）与 `:65–66`（无 journal 的 recover）会被新闸挡住 | §1 白名单、§4「既有测试的最小适配与计数口径」 | 旧集逐例 ＋ C1–C23 |
| J3-3 | 确认与执行目录 | v3 比对去空格后的目录，`cli.py:284` 却把原参数交给内核 | §2.1、§2.4 | C13、C19 |
| J3-4 | 交互提示与 JSON | `confirm.py:70–73` 的提示经 `input()` 写到 stdout，与 `--json` 结果同流；同函数已留 `input_fn` 注入点 | §2.1、§2.4、§2.8 | C16 |
| J3-5 | 回退写域 | v3 §6 的字节快照只覆盖两份 Python 源码，§1 却含三份规范文档 | §6「完整回退写域」 | — |
| J3-6 | 文案与现行约束 | `m2-p0-shared-20261120/API-CONTRACT.md:134–136` 的旧非 TTY 约定与 J3-R4 冲突；内核安装模式无备份、覆盖失败后的回滚自身可能失败 | §2.1、§2.6、§2.7、§7.2 | C1、C6、C20 |

---

## 0B 逐项修改对照（v4 → v5；总调度 R2 局部收指示第 2 项）

| # | 指示项 | v4 | v5 | 落点 |
|---|---|---|---|---|
| 1 | 统一非交互 import/recover 与 L1 演练例外 | §2.3 首句写「非 TTY 下 import / recover 恒失败」，与同节表格里演练放行相抵；例外散在两处 | 五种命令形态 × 交互／非交互的矩阵；例外只属于 `import --dry-run`；`recover` 没有演练形态，故无例外 | §2.3、C23 |
| 2 | 逐种写明备份、回滚条件与失败结果 | 文案只有「安装／覆盖」两种，把内核的 update 称作「覆盖模式」，漏了 repair；没有写备份阶段失败、复验、进程被杀与 recover 两个动作 | 新增 §2.9：导入写域，加十种运行形态的备份／回滚条件／失败结果，逐项带内核行号 | §2.9、F19–F20 |
| 3 | 正文、用例、写域一致 | C20 只断言「两端文案同源」，没有断言内容；帮助文本与 GUI 演练提示的改动没有进 §1 | 文案定稿写入 §2.9，C20–C23 逐句断言；§1 增补 `cli.py` 的帮助文本与文档串、`delivery_tab.py` 的演练日志行；`workers.py` 文档串不在写域，登记 | §1、§2.5、§2.9、§4、§6、§7.1 |
| 4 | 新登记的内核事项 | — | REG-J3-03～05（v5 时为读码所见、未复现，不在本批修；**v6 更正**：REG-J3-03 已经 R5 隔离回归 19 例复现并由独审逐例重跑确认，见 §7.1） | §7.1 |

---

## 0 缺陷事实（只读取证，均已命令核实）

| # | 事实 | 取证命令与结果 |
|---|---|---|
| F1 | `confirm.py` 已定义 **L3 = delivery import** | `core/confirm.py` 头注释：「L3：delivery import 等写 DATA_ROOT 的最高危操作」 |
| F2 | **三端均未使用 L3** | `grep -rn "ConfirmLevel.L3" quantstudio/` → 仅 `confirm.py` 内 3 处定义/判断，**零调用方** |
| F3 | CLI `import` 无任何确认 | `grep -c require_cli delivery/cli.py` → **0** |
| F4 | CLI `recover` 同样无确认 | `_cmd_recover` 直接调 `recover_journal(action=...)` |
| F5 | CLI **没有 `--yes` 参数** | `grep '"--yes"' delivery/cli.py` → 无 |
| F6 | GUI `import` 无确认框 | `_do_import` 仅校验目录非空即启动 worker，**无 `QMessageBox` 确认** |
| F7 | GUI **没有 recover 入口** | `grep -n "recover" delivery_tab.py workers.py` → 无 |
| F8 | Web 无 delivery 面 | `grep -rn delivery quantstudio/web/` → 0（故本方案只涉 CLI/GUI 两端） |
| F9 | `require_cli` 在 `yes=True` 时对任意等级直接放行 | `core/confirm.py:66-67`：`if yes: return True` 位于等级判断之前（共享层隐患，根治登记见 §7.1，不在本批修） |
| F10 | `require_cli` 只 strip 用户输入，不 strip `expected_typed` | `core/confirm.py:73,75`：`answer = input(...).strip()` 之后直接 `answer == expected_typed` |
| F11 | 确认提示阶段的 EOF / Ctrl+C 未被捕获 | `core/confirm.py:73` 直接调用 `input()`，无 `EOFError` / `KeyboardInterrupt` 处理 ⇒ 以 traceback 形式泄露调用栈 |
| F12 | CLI 退出码契约与入口 | `delivery/cli.py:7-8` 文档串：`2 用法 … 130 用户中断`；`main()` 在 `cli.py:578-584`，handler 返回 int |
| F13 | 规范契约与实现不一致 | `specs/003-delivery-bundle-import/contracts/cli.md:13` 写的是 `import --import-dir PATH [--dry-run] [--yes] …`；同目录 `quickstart.md:115` 写「会打印动作摘要并要求 [y/N]」；实现两者皆无（F3、F5） |
| F14 | 演练并非物理零写 | `import_kernel.py:423`（`heals_stale_lock`，陈锁可回收时回收一次）、`:433`（`probe_dir_writable` → `winenv.py:31–34`：`mkdir(parents=True, exist_ok=True)` ＋ 创建并删除 `.qs_delivery_probe_*` 临时文件）均先于 `:450` 的 `if dry_run: return`；`cli.py:279` 的文档串却写「dry-run 只做只读校验，不取锁不写盘」 |
| F15 | 确认提示与机读结果同流 | `core/confirm.py:70–73`：`input()` 把提示写到 stdout，而 `--json` 的结果对象也在 stdout。同函数已留 `input_fn` 注入点 |
| F16 | 包目录可由上一层解析得到 | `delivery/probe.py:160–189` `locate_package`：所选目录自身含 `manifest.json` 即用它，否则取其下**恰一个**含 `manifest.json` 的子目录，多个并列判歧义。用户输入的目录与内核实际使用的包目录可以不同 |
| F17 | 旧 P0 契约与已裁范围冲突 | `docs/evidence/web-agent/m2-p0-shared-20261120/API-CONTRACT.md:134–136`：L3「非 TTY 需 typed 参数/`--confirm-import`；`--dry-run` 免」、`--json` 输出 `{ok, code, exit_code, job}`。前者留了无人值守通道，与 J3-R4＝A（不提供豁免）冲突；后者与现行 `_emit_json`（`cli.py:44–56`：`{ok, exit_code, subcommand, result}`）不一致 |
| F18 | 内核并非统一自动回滚 | `import_kernel.py:498–527`：安装模式无备份；`:529–541`：覆盖失败时尝试回滚，回滚本身可能失败（`ROLLED_BACK=9` / `ROLLBACK_FAILED=10`）；成功后无自动回滚；`recover_journal`（`:574–644`）作用于残留 journal |
| F19 | 运行形态与内核分支（v5 实读） | 三模式 `install` / `update` / `repair`（`import_kernel.py:184–194`）；回滚只包裹覆盖阶段（`:529–541`）；备份阶段失败不回滚、异常直接上抛并留下 journal（`:246–248`、`:498–527`）；复验只出报告（`:543–546`）；`recover` 的 continue 分支续做覆盖时不包裹回滚（`:617–633`） |
| F20 | 安装模式不备份已存在的同名文件（**v6 更正：已复现**，见 §7.1 REG-J3-03） | `:512–527` 把三件一律登记为「本次创建」（`backup_name=None`），不看磁盘上是否已有；回滚按「创建」删除（`:318–319`）。另：`gui/workers.py:699` 的文档串同样写「仅演练不写盘」 |

**后果**：当前 `qs-deliver import` 可在**零确认**下替换 `DATA_ROOT` 主库（`import_kernel` 做 `os.replace` 原子替换 + journal），这是 P5 之前必须堵的最高危缺口。

**2026-11-24 复核（本节点实读源码）**：F3–F7 逐条复现成立——`delivery/cli.py` 与 `gui/tabs/delivery_tab.py` 内 `require_cli`、`--yes` 零命中；import / recover 子解析器未注册 `--yes`（`cli.py:530-543`）；`_do_import` 仅校验目录非空即启动 worker（`delivery_tab.py:182-192`）。2026-11-25 为 v4 复读确认 F14–F18。

---

## 1 范围（严格限定）

| 类别 | 文件 | 允许改动 |
|---|---|---|
| 修改 | `quantstudio/delivery/cli.py` | 新增：确认调用、`--yes` 的注册与拒绝、提示走 stderr 的输入注入、L3 拒绝输出辅助函数；`_cmd_import` 传给内核的目录改为与确认所用同一值（§2.4）；`--dry-run` 的帮助文本与 `_cmd_import` 文档串如实描述副作用（§2.5）。**不改**内核调用方式与既有输出格式 |
| 修改 | `quantstudio/gui/tabs/delivery_tab.py` | 新增类型化确认对话框（含 `QInputDialog` 导入）；演练日志行如实描述副作用（§2.5）；**不改** worker 调用与结果展示 |
| 新增 | `quantstudio/delivery/l3_text.py` | **v4 新增**：三端共用的 L3 确认文案构造（纯函数，不含业务判断；CLI 与 GUI 共同引用，Web 侧 P5 可复用） |
| 新增 | `tests/test_delivery_confirm_levels.py` | 确认级契约测试（§4） |
| 修改 | `tests/test_delivery_cli_commands.py` | **v4 新增**：只适配 ⑤（:57–58）与 ⑦（:65–66）两处调用的前置，使其通过 L3 闸门后仍真实走内核（§4「既有测试的最小适配与计数口径」）；断言对象不变 |
| 新增 | `docs/evidence/web-agent/delivery-import-l3-20261124/{IMPLEMENTATION.md,anchor/}` | 实施报告与回退锚（§6） |
| 修改 | `specs/003-delivery-bundle-import/contracts/cli.md`、`specs/003-delivery-bundle-import/quickstart.md`、`data/README.md` | 文档同步：import 的确认方式与 `--yes` 语义按实施后的契约改写（F13） | **v3 新增**：只改与 import / recover 确认相关的段落 |
| 修改 | `CHANGELOG.md`、`README.md` | 迁移指引（§3） | **v3 新增**：两文件现处 P3 锚清单冻结集，须排在 P3 定稿之后 |
| 修改（只追加） | `docs/evidence/web-agent/m2-p0-shared-20261120/API-CONTRACT.md` | 在 §3 末尾追加「后继勘误」段并指向本方案，不改原行（F17、§7.2） | **v4 新增**：该文件未入库，回退走字节快照 |
| 修改 | 文档（本文件 + 变更记录） | — |

**明确禁止**：`quantstudio/delivery/{export_kernel,verify,import_kernel,manifest,journal,probe,constants,config,stats,winenv}.py` 一律不动；`quantstudio/core/confirm.py` 不动（R1＝A）。新增的 `quantstudio/delivery/l3_text.py` 只放文案构造，不属内核模块。

**登记说明（2026-11-24 总调度审核意见）**：本方案改动面在 CLI / GUI delivery 壳层，**不属于 Web 范围**。上表即申报的白名单；任务实例须经总调度**单独登记并指派**后方可实施，不随 Web 范围任务（P4）一并派发。

**T-C 归属（2026-11-24 用户裁定②）**：扩大节点 23 职责，本任务由 Web页面功能开发会话承接。裁定理由（原话见 `node23-admission-20261124/user-rulings-20261124.md`）：CLI、GUI、Web 三端功能须同步一致，一个会话统一维护。任务实例已经总调度登记（`GOV.J3_DELIVERY_IMPORT_L3`）；实施仍须 Codex 复核（针对 v5）＋用户批准（K8）。

---

## 2 设计

### 2.1 CLI：`import` 接入 L3（类型化确认）

```python
# delivery/cli.py  新增私有辅助（import / recover 共用；J3-4）
def _confirm_input(prompt: str) -> str:
    """提示送 stderr，从 stdin 读一行；stdout 只留给机读结果。"""
    sys.stderr.write(prompt)
    sys.stderr.flush()
    line = sys.stdin.readline()
    if not line:
        raise EOFError
    return line.rstrip("\r\n")


# delivery/cli.py  _cmd_import 开头（早于内核导入与内核调用）
if args.yes:                                            # ① K2：--yes 恒拒，与是否演练无关
    return _l3_refused(args, "import",
                       "import 不接受 --yes（最高危操作必须交互式输入目标路径确认）")

import_dir_effective = args.import_dir.strip()         # ② J3-3：显示、确认、传参同一值
package_dir, _problems = P.locate_package(Path(import_dir_effective))   # 只读定位，仅用于显示（F16）
if not args.dry_run:                                    # 演练免确认（§2.5）
    if not sys.stdin.isatty():                          # 非 TTY：fail-closed（§2.3）
        return _l3_refused(args, "import",
                           "非交互终端无法完成 L3 类型化确认，且 import 不接受 --yes；请在交互终端执行")
    from quantstudio.core.confirm import ConfirmError, ConfirmLevel, require_cli
    from .l3_text import l3_import_warning_text
    try:
        require_cli(
            ConfirmLevel.L3,
            l3_import_warning_text(import_dir=import_dir_effective, package_dir=package_dir,
                                   data_root=P.data_root()),     # 文案与内核真实分支一致（F18）
            yes=False, is_tty=True,
            input_fn=_confirm_input,                    # F15：提示走 stderr
            expected_typed=import_dir_effective,        # 与下方内核实参同一值
        )
    except ConfirmError:
        return _l3_refused(args, "import", "确认输入不匹配")
    except (EOFError, KeyboardInterrupt):               # K6：中断＝确认失败，不出 traceback
        return _l3_refused(args, "import", "确认被中断（EOF/Ctrl+C）")

# 既有内核调用只改一处实参（原为 Path(args.import_dir)）
# result = import_bundle(import_dir=Path(import_dir_effective), …, dry_run=bool(args.dry_run), …)
```
```python
# delivery/cli.py  新增私有辅助函数（import / recover 共用；K1 固定文案格式）
def _l3_refused(args: argparse.Namespace, subcommand: str, reason: str) -> int:
    """L3 确认未通过：在内核调用之前返回 2。码恒为 L2_REQUIRED，级由 [L3] 标记承载。"""
    payload = {"code": "L2_REQUIRED", "level": "L3", "message": reason}
    if getattr(args, "json", False):
        _emit_json(subcommand, False, 2, payload)
    else:
        sys.stderr.write(f"L2_REQUIRED: [L3] {reason}，未执行\n")
    return 2
```

**类型化目标的选择理由**：用**用户本次输入的 `--import-dir`（去首尾空格）**作为 typed token，而非固定字符串；该值同时是交给内核的实参（J3-3）。
- 固定串（如 `IMPORT`）易被肌肉记忆直接敲入，失去「确认具体目标」的意义；
- 让用户重敲路径可强制其注视目标目录，且能挡住「以为指向 A 实际指向 B」的误操作
  （呼应知识条目 **DB-2026-0011**：`--import-dir` 指向包目录本身 vs 父目录的混淆）。

**实施细则（供 Codex 复核）**：
- 拒绝一律发生在内核调用之前。`_cmd_import` 内 `import_kernel` 是函数内延迟导入（`cli.py:280`），确认闸门放在它之前 ⇒ 拒绝路径连内核模块都不导入。
- **同一值三用（J3-3）**：`import_dir_effective` 同时用于提示显示、`expected_typed` 与 `import_bundle(import_dir=Path(import_dir_effective))`；内核实收值与用户确认值逐字符相同（C13）。定位到的实际包目录只用于显示，不参与比对。
- **提示走 stderr（J3-4）**：经 `require_cli` 的 `input_fn` 注入 `_confirm_input`，提示不再经 `input()` 写到 stdout；`--json` 时 stdout 只有结果对象（C16 对完整 stdout 做 JSON 解析）。
- **定位只为显示**：`locate_package`（`probe.py:160–189`）只做 `exists/is_dir/iterdir`，无写入；定位失败不在此处拒绝，交由内核返回既有的包问题文案。
- 壳层先行判定 TTY 并给专用文案：`require_cli` 在 `is_tty=False` 时的既有文案是「非交互模式必须显式 --yes」（`confirm.py:69`），在 L3 已拒 `--yes` 的前提下会误导；`confirm.py` 不在白名单，故由壳层承载文案，判定仍是 fail-closed。
- 「按原样输入」的提示经 `message` 实参承载：`require_cli` 的提示模板不可改（`confirm.py:70-72`）。

### 2.2 `--yes` 不得绕过 L3（R2＝A；实现细节按 K2）

`confirm.require_cli` 当前实现 `if yes: return True`（对 L2/L3 一律放行，F9），
**直接复用会违反要求**。故 CLI 侧在调用前拦，且：

| K2 必做项 | 设计 |
|---|---|
| 显式注册 | `import` 与 `recover` 两个子解析器各加 `--yes`（`action="store_true"`，help 写明「对 import/recover 无效」）。现状是参数不存在，传入会落进 argparse 的 `unrecognized arguments`（exit 2）——结果虽对，文案误导（`cli.py:530-543`） |
| 专用拒绝文案 | `L2_REQUIRED: [L3] import 不接受 --yes（最高危操作必须交互式输入目标路径确认），未执行`；`recover` 同式 |
| 拒绝位置 | 内核调用之前（§2.1）；C3 / C8 同时断言「内核零调用」与「输出不含 `unrecognized arguments`」 |

```python
# delivery/cli.py  build_parser()：i（import 子解析器，:530）与 r（recover 子解析器，:539）各加一行
i.add_argument("--yes", action="store_true",
               help="对 import/recover 无效：L3 必须交互式类型化确认，传入即拒绝")
r.add_argument("--yes", action="store_true",
               help="对 import/recover 无效：L3 必须交互式类型化确认，传入即拒绝")
```

→ 不改 `core/confirm.py`（R1＝A、R2＝A）：CLI 壳层显式拒绝 `--yes`，`confirm.py` 语义不变，其他命令（L2 用 `--yes`）不受影响，符合「纯增益、不外溢」。根治登记见 §7.1（K3）。

**`--yes` 检查位于演练分支之外（J3-1）**：v3 把它嵌在 `if not args.dry_run:` 之内，`import --dry-run --yes` 会绕过拒绝。v4 把它提到最前，演练与实跑同样在内核调用前被拒，独立用例 C17。

### 2.3 非交互（非 TTY）：拒绝，唯一例外是 L1 演练

§2.2 已禁 `--yes`。非交互终端无法完成类型化确认，所以**实跑一律 fail-closed**。演练不替换数据，属 L1，不受此限。

| 命令形态 | 交互 TTY | 非交互（管道 / CI / cron） |
|---|---|---|
| `import`（实跑） | 须类型化确认（§2.1） | 拒绝，exit 2，壳层专用文案 |
| `import --dry-run`（L1 演练） | 免确认，直接执行 | **例外：允许**，直接执行 |
| `import --dry-run --yes` | 拒绝，exit 2 | 拒绝，exit 2 |
| `import --yes` | 拒绝，exit 2 | 拒绝，exit 2 |
| `recover --action continue` / `rollback` | 须类型化确认（§2.7） | 拒绝，exit 2；**没有演练形态，故无例外** |

- **例外只属于 `import --dry-run`**。它是自动化场景的唯一通道（§3 迁移指引所指），副作用范围见 §2.5。
- **例外不延伸到 `--yes`**：演练与 `--yes` 同时出现，仍在内核调用前被拒（C17）。
- **`recover` 没有例外**：它的子解析器只有 `--action`、`--config-dir`、`--json`（`cli.py:539–543`），没有演练形态，所以非交互下恒拒绝（C23）。需要演练恢复时，只能由人在交互终端执行。
- GUI 的确认走对话框，不受本节约束；GUI 同样没有 recover 入口（F7）。

**说明**：自动化脚本因此无法执行真实的 import 与 recover。这符合预期——L3 的本质就是「必须有人在场」（R4＝A）。

### 2.4 错误确认输入拒绝与 strip 细则（K6）

- 任何不等于目标值的输入（含空串、`yes`、大小写差异）一律拒绝。
- **两侧统一 strip，且同一值三用（J3-3）**：`require_cli` 只对用户输入做 `strip()`，不处理 `expected_typed`（F10）。壳层先得 `import_dir_effective = args.import_dir.strip()`，显示、确认、传参都用它。v3 是「比对去空格后的值、把原参数交给内核」，两者可以不同；v4 更正。recover 的目标值固定为 `continue` / `rollback`，无空格问题。
- **提示文案写明「按原样输入」**：经 `message` 实参承载（§2.1）。
- **边界用例入测试**：`--import-dir` 带首尾空格，断言内核实收参数与用户确认值相同（C13）；输入上一层目录时，提示里显示的实际包目录与内核定位结果相同（C19）。
- **中断即确认失败**：确认提示阶段的 `KeyboardInterrupt` / `EOFError` 由壳层捕获，统一走 `_l3_refused`（exit 2），不得以 traceback 形式泄露栈（C14 / C15）。

### 2.5 `dry-run` 免确认，但须按内核现状声明副作用（J3-1）

**与现有内核相容的壳层契约**（依据 `import_kernel.py:387–451`）：

| 项 | 演练（`dry_run=True`） | 实跑 |
|---|---|---|
| 取写锁、建 journal、备份、覆盖 | 不做 | 做 |
| 陈锁自愈（`:423`） | **会执行**：诊断 stale/reclaimable 时回收一次（写锁目录） | 同 |
| 数据目录写探测（`:433` → `winenv.py:27–37`） | **会执行**：目录不存在则创建；创建并删除一个 `.qs_delivery_probe_*` 临时文件 | 同 |
| 包校验（`:438`） | 执行；包内库只读打开，SQLite 走 `mode=ro&immutable=1` | 同 |
| 类型化确认、非 TTY 检查 | 免 | 必须 |

演练不替换 `DATA_ROOT` 内容，不属 L3；但它**不是物理零写**。v3 与 `cli.py:279` 文档串的「不写盘」表述不准确，v4 更正。

- **确认级**：L1，免确认；非 TTY 可执行。这是自动化演练的唯一通道（§3 迁移指引所指）；R4＝A 的「无人值守无豁免」只约束实跑。
- **文案（两处，均在本批写域内）**：`quantstudio/delivery/cli.py` 里 `--dry-run` 的帮助文本（现写「只做只读校验，不取锁不写盘」，`:533`）与 `_cmd_import` 的文档串（`:279`），以及 `quantstudio/gui/tabs/delivery_tab.py` `_do_import` 的演练日志行（`:188–190`），统一改为 §2.9 的演练文案。`quantstudio/gui/workers.py:699` 的文档串同样不准确，但不在本批写域，不动，登记于 §7.1。
- **`--dry-run` ＋ `--yes`**：`--yes` 检查在演练分支之外，先于内核被拒（C17）。
- **若坚持演练物理零写**：属内核事项，另立 REG-J3-02（§7.1），不在本批；本批不改 `import_kernel.py`。
- **新增用例**：C18（非 TTY 演练不触发确认，且内核收到 `dry_run=True`）。

GUI 的 `dry_run_cb` 勾选时同理。

### 2.6 GUI：类型化确认（不用 Y/N）

```python
# quantstudio/gui/tabs/delivery_tab.py  _do_import：_require_dir 通过之后（:184-185）、_set_busy(True) 之前（:187）
if not dry_run:
    typed, ok = QInputDialog.getText(
        self, "L3 确认 · 交付包导入",
        l3_import_warning_text(import_dir=import_dir, package_dir=None, data_root=data_root)
        + "\n请按原样输入目标包目录以确认（不提供 Y/N 快捷确认）：",
    )
    if not ok or typed.strip() != import_dir:     # import_dir 在 :183 已 strip
        self._log("L2_REQUIRED: [L3] 确认未通过，导入未执行")
        QMessageBox.warning(self, "已取消", "确认输入不匹配，导入未执行。")
        return
```

- `QInputDialog` 加入文件顶部 `PyQt6.QtWidgets` 导入元组（`delivery_tab.py:10-12`，现含 `QMessageBox`、不含 `QInputDialog`）。
- 闸门位置：放在 `_set_busy(True)` **之前**，取消时页签不进入忙态、不写「开始导入」日志（C10）。

**为何不用 `QMessageBox.question`**：Y/N 对话框可被回车键默认按钮一键通过，与「最高危操作」不匹配。
`QInputDialog.getText` 强制键入，且与 CLI 的 typed token 语义对齐（三端一致性）。

- **文案与 CLI 同源（J3-6）**：确认文案取自 `quantstudio/delivery/l3_text.py` 的同一构造函数（GUI 侧传入 worker 所用的 `data_root`），与内核真实分支一致（F18）。v3 的「导入前自动备份，失败自动回滚」对安装模式与回滚失败两种情形不成立，v4 更正；C20 断言两端文案逐字相同。

### 2.7 `recover --action continue/rollback` 同属 L3

`recover` 会改写 `DATA_ROOT`（`restored_files` / `deleted_created_files`），危害与 import 同级。

```python
# delivery/cli.py  _cmd_recover 开头（早于 :333 的 import_kernel 导入与 :336 的内核调用）
if args.yes:                                            # K2：--yes 恒拒，先于一切
    return _l3_refused(args, "recover",
                       "recover 不接受 --yes（最高危操作必须交互式输入动作名确认）")
if not sys.stdin.isatty():
    return _l3_refused(args, "recover",
                       "非交互终端无法完成 L3 类型化确认，且 recover 不接受 --yes；请在交互终端执行")
from quantstudio.core.confirm import ConfirmError, ConfirmLevel, require_cli
from .l3_text import l3_recover_warning_text
try:
    require_cli(ConfirmLevel.L3,
                l3_recover_warning_text(args.action),  # 与内核真实分支一致（F18）
                yes=False, is_tty=True, input_fn=_confirm_input,
                expected_typed=args.action)             # typed = "continue" / "rollback"，同一值传给内核
except ConfirmError:
    return _l3_refused(args, "recover", "确认输入不匹配")
except (EOFError, KeyboardInterrupt):
    return _l3_refused(args, "recover", "确认被中断（EOF/Ctrl+C）")
```
typed token 用 **action 值本身**（`continue`/`rollback`），而非路径——因为 recover 的危险在于
「选错方向」（继续完成 vs 回滚），让用户重敲 action 能有效防误选。

**注意**：`recover` 在「无残留 journal」时本就无写动作，但壳层无法在不调用内核的前提下得知，故一律先确认（fail-closed）。

GUI：当前**无 recover 入口**（F7）。本方案**不新增** GUI recover（R3＝A）；仅在设计上登记：
若未来新增，必须同用 typed 确认。→ 登记为已知不对称，见 §7（R3＝A）。

### 2.8 三端确认与错误映射

| 端 | import | recover | dry-run | 生产只读 |
|---|---|---|---|---|
| CLI | L3 typed＝`import_dir.strip()` | L3 typed＝`action` | 跳过确认 | 不适用（CLI 无该开关） |
| GUI | L3 typed＝`import_dir` | **无入口**（R3＝A） | 跳过确认 | 不适用 |
| Web | **不存在**（P5 范围） | — | — | — |

**错误码统一（K1：全文只使用 `L2_REQUIRED`，级由 `[L3]` 标记承载）**——沿用 `confirm.ConfirmError` 既有码，不新增（R1＝A）：

| 情形 | 非 `--json` 输出（stderr） | exit |
|---|---|---|
| `--yes` 用于 import / recover（含 `--dry-run --yes`） | `L2_REQUIRED: [L3] <子命令> 不接受 --yes（…），未执行` | 2 |
| 非 TTY | `L2_REQUIRED: [L3] 非交互终端无法完成 L3 类型化确认…，未执行` | 2 |
| 输入不匹配 / 空输入 | `L2_REQUIRED: [L3] 确认输入不匹配，未执行` | 2 |
| 确认提示阶段 Ctrl+C / EOF | `L2_REQUIRED: [L3] 确认被中断（EOF/Ctrl+C），未执行` | 2 |
| GUI 取消 / 不匹配 | 日志区一行同式＋提示框；worker 不启动 | 不适用 |

- `--json` 形态：stdout 输出单个 JSON 对象（`_emit_json`，沿「stdout 只留结果」的既有约定，`cli.py:59-60`）：`ok=false`、`exit_code=2`、`result.code="L2_REQUIRED"`、`result.level="L3"`、`result.message=<原因>`（C16）。
- **stdout 纯净（J3-4）**：交互提示经 `input_fn` 送 stderr，进度本就走 stderr（`cli.py:59–83`）；`--json` 时 stdout 自始至终只有一个 JSON 对象。C16 对交互成功、拒绝、EOF 三种情形的**完整 stdout**做 JSON 解析。
- **K1 更正说明**：v1 稿 §2.2 示例代码打印过一个 L3 专用错误码，与 §2.8、§7-R1 的「沿用 `L2_REQUIRED`」口径不一；v2 起全文统一为 `L2_REQUIRED: [L3] …`，C3 / C8 的断言同步改为该格式。**实施报告须注明此更正。**
- **exit 2 的口径**：确认失败一律 exit 2。确认提示阶段的 Ctrl+C / EOF 按 K6 同取 2——此时内核尚未启动，不适用 `cli.py` 文档串里「130 用户中断」（那是内核执行阶段的中断码，本方案不改）。此口径供 Codex 复核确认。

### 2.9 运行形态 × 备份 × 回滚条件 × 失败结果（逐种）

确认文案（`l3_text.py`）、用例（C20–C23）与改动写域（§6）都以此表为准。v4 的文案只写了「安装／覆盖」两种，把内核的 update 称作「覆盖模式」，漏了 repair，v5 更正。下列各行均为内核实读（`import_kernel.py`）；其中安装模式一行已由 REG-J3-03 的 R5 隔离回归实测覆盖（19 例，独审逐例重跑确认），其余行仍是内核实读、未单独运行复现。

**导入写域**（导入本身在数据根下写什么）：

| 运行形态 | 写入内容 |
|---|---|
| 演练 | 不建 journal、不建备份目录、不替换三库。可能发生的写入只有三项：陈锁回收（条件触发）、数据目录不存在时创建、创建后删除一个探测临时文件（§2.5） |
| 实跑（三种模式） | journal `import_journal.json`（建成、推进、成功后删除）；备份目录 `backup_import_<时间戳>/`（**纯安装＝三件都不存在时不建；安装模式下有导入前已存在的文件时与会更新/修复模式一样建**，见 REG-J3-03）；三库先落 `<文件名>.incoming` 再 `os.replace` 到位；修复模式另在 journal 里留不可读主库的取证摘要 |

**逐种表**：

| 运行形态 | 判定 | 备份 | 回滚触发条件 | 失败结果 |
|---|---|---|---|---|
| 演练 `import --dry-run` | 恒为演练 | 无 | 不适用（零改动） | 前置不满足 ⇒ 内核拒绝码，零改动；通过 ⇒ exit 0 |
| 安装 install | 数据根下没有 `quantstudio.db`（`:184–194`） | **分两种**：纯安装（三件都不存在）无备份，三件登记为「本次创建」（`:512–527`）；**安装＋导入前已存在的同名文件 ⇒ 先移入 `backup_import_<时间戳>/`，该件登记为 `replaced`**（REG-J3-03 修复后；修复前这两种都被登记为「创建」） | 覆盖阶段（`:529–541`）任一步抛异常 ⇒ 回滚＝把备份移回原位＋删除本次创建的文件（`:312–319`） | 覆盖失败且回滚成功 exit 9；回滚失败 exit 10。修复后预存件由回滚放回原位、逐字节一致 |
| 更新 update | 主库存在且可读 | 每个已存在的文件移入备份目录（同卷移动，否则复制后删源，`:238–243`）；不存在的文件登记为创建 | 同上；回滚＝把备份移回原位（`:312–317`）＋删除本次创建的文件 | 同上 |
| 修复 repair | 主库存在但不可读，且未加 `--no-repair` | 同更新；另对不可读主库取字节数与 SHA（`:229–237`） | 同上 | 同上。加了 `--no-repair` ⇒ 前置拒绝 exit 5（`:409–410`） |
| 实跑任意模式：备份阶段失败 | 源文件原本可读时 `_backup` 抛异常（`:246–248`） | — | **不触发回滚**——回滚只包裹覆盖阶段 | 异常直接上抛（CLI 不捕获）；journal 残留，下次导入 exit 7，须先 `recover` |
| 实跑任意模式：复验异常 | `:543–546` 只出报告 | — | 不触发回滚 | 仍判成功 exit 0，结果里带复验读数 |
| 实跑任意模式：进程被杀 | journal 已建 | — | — | 下次导入 exit 7（`:397–408`）；由 `recover` 决定 continue 或 rollback |
| `recover --action rollback` | 有残留 journal | — | 即回滚本身 | 成功 exit 0；回滚失败 exit 10（`:610–615`） |
| `recover --action continue` | 有残留 journal | 按原 journal 续做，必要时补备份（`:622–626`） | 续做的覆盖阶段**不包裹回滚**（`:628–630`） | 异常直接上抛；journal 仍在，可再次 recover |
| `recover`（无残留 journal） | — | — | — | exit 7（`:588–591`） |

取锁之前的拒绝都是零改动：配置冲突 5、残留 journal 7、找不到包 4、采集在跑 3、写锁被持有 3、目录不可写 3、包校验不通过取包校验码、空间不足 3、取锁失败 3（`:387–484`）。

**文案定稿**（供逐字复核；`l3_text.py` 的四个构造函数各出一段，花括号处运行时填入）：

| 用途 | 文案 |
|---|---|
| 实跑 import 的警示段 | 将向数据根 {data_root} 写入三库：quantstudio.db、qfq_aux.db、qfq_aux_mcp_gen1.db。运行模式由内核判定：安装模式（主库不存在）先创建；安装模式下已存在的同名文件同样先移入 backup_import_<时间戳>；更新与修复模式先把现有文件移入 backup_import_<时间戳>，再替换。只有替换阶段失败才会自动回滚，回滚本身也可能失败（需人工 recover）。备份阶段失败或进程中断会留下恢复记录（journal），下次导入会被拒绝，须先执行 qs-deliver recover。成功后不会自动回滚。 |
| 演练的提示 | 演练不替换数据；可能回收陈锁，并在数据目录创建后删除一个探测临时文件。 |
| recover continue 的警示段 | 将续做一次未完成的导入（continue）：按恢复记录继续备份与替换。续做的替换阶段若失败不会自动回滚，恢复记录保留，可再次 recover。 |
| recover rollback 的警示段 | 将回滚一次未完成的导入（rollback）：把备份移回原位，并删除本次导入创建的文件。回滚本身也可能失败。 |

壳层不在确认前预判运行模式：模式由内核判定，壳层若自行预判就得复制内核的判定顺序，违背「壳层零业务判断」。所以实跑文案把三种模式并列列出。

---

## 3 迁移说明与行为变更记录

| 项 | 变更前 | 变更后 | 兼容性 |
|---|---|---|---|
| `qs-deliver import`（交互 TTY） | 直接执行 | 需输入包路径确认 | **破坏性**：脚本化交互会被挡 |
| `qs-deliver import --yes` | 参数不存在（argparse 报 `unrecognized arguments`） | 被显式拒绝（专用文案） | 新增拒绝路径 |
| `qs-deliver import --dry-run` | 执行；帮助文本写「不取锁不写盘」 | 行为不变；帮助文本与 GUI 演练提示如实描述三项副作用（§2.5） | 完全兼容 |
| `qs-deliver recover --action X` | 直接执行 | 需输入 action 确认 | 破坏性 |
| `qs-deliver recover --yes` | 参数不存在 | 被显式拒绝 | 新增拒绝路径 |
| GUI 导入（非 dry-run） | 一键执行 | 需键入路径 | 破坏性 |
| GUI 导入（dry-run） | 一键执行 | **不变** | 完全兼容 |

**迁移指引**（写入 CHANGELOG / README 及 §1 所列规范文档；CHANGELOG 与 README 现处 P3 锚清单冻结集，这部分同步须排在 P3 定稿之后）：
- 需要自动化导入的场景**不再支持**（这是 L3 的设计目的）；
- 演练请用 `--dry-run`（免确认、非 TTY 可跑；它会回收陈锁并在数据目录创建后删除一个探测临时文件，见 §2.5）；
- 若确有无人值守导入需求，须走**用户裁定的专用豁免机制**（不在本方案，属 P5 讨论）；
- 非交互下唯一能跑的是 `import --dry-run`；`recover` 没有非交互通道（§2.3）；
- 各运行形态下备份、回滚与失败结果的逐种说明见 §2.9，确认文案按同一张表生成。

---

## 4 测试计划 `tests/test_delivery_confirm_levels.py`

| # | 用例 | 判据 |
|---|---|---|
| C1 | CLI import（TTY，输入正确路径）→ 继续 | `rc` 进入内核执行路径 |
| C2 | CLI import（TTY，输入错误）→ exit 2，**内核未被调用** | monkeypatch `import_bundle` 断言零调用 |
| C3 | CLI import `--yes` → exit 2；输出含 `L2_REQUIRED: [L3]`，**不含** `unrecognized arguments`；内核零调用 | K1 / K2 |
| C4 | CLI import 非 TTY → exit 2；输出含 `L2_REQUIRED: [L3]`；内核零调用 | `sys.stdin.isatty` 模拟 |
| C5 | CLI import `--dry-run` → **不调用确认** | monkeypatch `require_cli` 断言零调用 |
| C6 | CLI recover（TTY，输入 `continue`）→ 继续 | — |
| C7 | CLI recover（TTY，输入 `rollback` 但 action=continue）→ exit 2 | — |
| C8 | CLI recover `--yes` → exit 2；输出含 `L2_REQUIRED: [L3]`，不含 `unrecognized arguments`；`recover_journal` 零调用 | K1 / K2 |
| C9 | GUI import（mock `QInputDialog` 返回正确）→ worker 启动 | — |
| C10 | GUI import（mock 返回错误）→ worker **未启动**，页签不进入忙态 | — |
| C11 | GUI import dry-run → 不弹确认框 | — |
| C12 | 元测试：`delivery/import_kernel.py` / `export_kernel.py` **零 diff** | 与获准且重新钉住的当次写前在位字节逐件比对 SHA-256；两文件不在本批改动面，已存在的 M/06丙冻结差异保留，不以 HEAD 干净或清洁工作树为前提。实施申请须带写前全字节、归属与核准记录、读回和定向回退边界；核准基线漂移即停，不提交、不回退、不清理冻结件。 |
| C13 | K6 strip ＋ J3-3：`--import-dir` 带首尾空格，输入去空格后的路径 → 继续；输入其他值 → exit 2。两种情况都断言**内核实收的 `import_dir` 等于用户确认值**（记录型替身捕获实参） | 同一值用于显示、确认、传参 |
| C14 | K6 中断：确认提示阶段 `KeyboardInterrupt` → `main()` 返回 2、不抛异常；内核零调用 | 令 `sys.stdin.readline` 抛异常模拟；子进程形态复核 stderr 无 `Traceback` |
| C15 | K6 EOF：确认提示阶段 `EOFError` → 同 C14 | — |
| C16 | `--json` 形态：对**完整 stdout** 做 `json.loads`——①拒绝：`ok=false`、`exit_code=2`、`result.code="L2_REQUIRED"`、`result.level="L3"`；②交互确认成功：`ok` 与内核结果一致；③EOF：同①的码，消息为「确认被中断」。三例 stdout 中不得出现提示文字 | J3-4 |
| C17 | `import --dry-run --yes` → exit 2；输出含 `L2_REQUIRED: [L3]` 与 `--yes` 专用文案；内核零调用 | J3-1／K2 |
| C18 | 非 TTY 下 `import --dry-run` → `require_cli` 零调用；内核收到 `dry_run=True` | J3-1 |
| C19 | `--import-dir` 指向包的上一层（恰一个子包）：提示文本中的实际包目录等于 `locate_package` 的结果，且等于内核最终使用的 `package_dir` | J3-3／F16 |
| C20 | CLI 提示与 GUI 对话框的警示文本都由 `l3_text.py` 同一构造函数生成（源码级断言两处调用同一函数），且逐句等于 §2.9 文案定稿的实跑段：数据根路径、三库文件名、「安装模式（主库不存在）先创建」、「安装模式下已存在的同名文件同样先移入 backup_import_<时间戳>」、「更新与修复模式先把现有文件移入 backup_import_<时间戳>」、「只有替换阶段失败才会自动回滚，回滚本身也可能失败」、「须先执行 qs-deliver recover」、「成功后不会自动回滚」 | J3-6／F18–F19 |
| C21 | `--dry-run` 帮助文本（`cli.py`）与 GUI 演练日志行（`delivery_tab.py`）都不再含「不写盘」，含「可能回收陈锁」与「探测临时文件」 | J3-1／F14 |
| C22 | recover 两种动作的提示分别含「续做的替换阶段若失败不会自动回滚」与「把备份移回原位，并删除本次导入创建的文件」；输入 `continue` 但提示属 rollback 时判不匹配 | 本轮修订／F19 |
| C23 | 非交互矩阵逐行断言：非 TTY 的 `recover --action rollback` → exit 2 且 `recover_journal` 零调用；非 TTY 的 `import --dry-run --yes` → exit 2；非 TTY 的 `import --dry-run` → 放行且内核收到 `dry_run=True` | 本轮修订／§2.3 |

### 既有测试的最小适配与计数口径（J3-2）

**受影响的既有用例**（`tests/test_delivery_cli_commands.py`，实读）：

| 位置 | 现状 | 新闸之后 | 适配 |
|---|---|---|---|
| ⑤ `:57–58` | 非 TTY 下真跑 `import`，期望 `Exit.OK` | 被「非 TTY」分支拒绝，exit 2 | 模拟 TTY 并经 `_confirm_input` 所读的 stdin 注入类型化输入，使其通过闸门后**仍真实走内核**；断言不变 |
| ⑦ `:65–66` | 非 TTY 下 `recover --action rollback`，无 journal，期望 `Exit.RECOVERY_NEEDED` | 同上，exit 2 ≠ 7 | 同上，输入 `rollback` |

适配只动这两处调用的前置，不 mock handler、不 mock `_Progress`，该文件头部的纪律照旧。

**计数口径**：新增 C 用例所在文件同样匹配 `tests/test_delivery_*.py`，总通过数必然变化，**不再以「总数 239」验收**，改为三件事分别核：

1. **旧集**：新增文件之外的既有用例逐例比对，失败集必须恰为历史两项（`test_delivery_asset_completeness_scan.py::test_delivery_scope_has_no_gap_now`、`::test_scanner_cli_exit_code`，根因见下表），其余全绿；
2. **C 集**：`tests/test_delivery_confirm_levels.py` C1–C23 全绿，单列计数；
3. **身份锁定**：两项历史失败的节点 ID 与根因写入实施报告；任何一项转绿或新增失败，都按「失败集变化」停批。

**测试入口与手法**：`cli.main([...])`（`cli.py:578`）进程内调用；TTY 用 `monkeypatch.setattr(sys.stdin, "isatty", lambda: True)`；输入用 `monkeypatch.setattr(sys, "stdin", io.StringIO(输入值 + 换行))`（壳层 `_confirm_input` 读 stdin）；EOF 用空串、中断用令 `readline` 抛 `KeyboardInterrupt` 模拟；内核零调用用记录型替身替换 `import_kernel.import_bundle` / `import_kernel.recover_journal`。GUI 用例沿 `tests/test_delivery_gui_offscreen.py` 的 offscreen 模式，patch `PyQt6.QtWidgets.QInputDialog.getText`。

### 既有 delivery 全量测试回归（K5 回归基线纪律）

**基线命令（全量）**：

```text
PYTHONUTF8=1 python -m pytest tests/test_delivery_*.py -q  →  239 passed, 2 failed
```

2026-11-24 本节点复跑与上一执行会话读数一致（85.32 s）。注意口径：只跑 `tests/test_delivery_export.py tests/test_delivery_verify.py` 两个文件实测为 **53 passed / 0 failed**，不能替代全量基线。

两项失败**均为既有失败，与本缺陷无关**：

| 失败用例 | 根因 | 是否本轮引入 |
|---|---|---|
| `test_delivery_asset_completeness_scan.py::test_delivery_scope_has_no_gap_now` | 资产完整性扫描把未入库文件计入，实报 **13 个缺口**：10 个来自 `.specify/bugs/firefly-engine-defects-20261025/.venv_145/` 与 `.venv_156/`（mtime 均为 2026-11-16），3 个来自 P3 锚目录内未入库的 `quantstudio/ptrade_deploy/runner.py` 副本 | **否** |
| 同上 `::test_scanner_cli_exit_code` | 同上（同一根因，`dacs.main` 返回 1） | **否** |

**根因更正**：v1 稿只记 `.venv_145`，归因不完整；上表为 2026-11-24 实测全量。

**回归纪律（K5）**：
1. 实施轮**先**复跑全量，确认失败集恰为上述同一两项，**再**改码；
2. **禁止**以「临时移除 venv」或「加扫描器排除规则」的方式取干净基线（v1 稿的该建议撤销，属计划外修改，确认不做）；
3. 实施后失败集有任何变化即**停批**。

**回归判据**：旧集 `239 passed + 同一 2 项失败` 逐例保持，**不得新增失败**；C 集另计（见上「计数口径」）。

**登记状态**：上述两项红测尚未登记 `docs/ISSUES.md`；该文件现处 P3 锚清单冻结集（登记会打破 P3 一致性检查），登记载体待总调度指定。

---

## 5 纯增益审计（铁律 18）

| 审计项 | 结论 |
|---|---|
| 是否影响其他功能 | **否**：只增确认闸门。`--yes` 在 import / recover 上由「参数不存在」变为「显式注册并拒绝」；`--dry-run --yes` 由 argparse 的 `unrecognized arguments`（exit 2）变为专用拒绝文案（仍 exit 2）；`--dry-run` / `export` / `verify` / `status` / `unlock` / `set` / cutover 路径不变 |
| 是否影响回测性能 | **否**：不在回测链路 |
| 是否影响回测精度 | **否**：不触数据口径 |
| 判型 | **新增检测型**：确认闸门从无到有。verdict 可被新证据改变（原本「静默放行」→ 现在「显式确认」），属报告真相 |
| 内核零改动 | 由 §1 白名单 + C12 元测试双重保证 |

---

## 6 回退条件与手段（K4：锚以写前态为准，不以 HEAD 为准）

| 触发 | 手段 |
|---|---|
| 任一 C 用例红 | 停批，按下方「完整回退写域」逐文件回退本批改动 |
| 既有 delivery 全量测试出现新增失败 | 同上 |
| 本批使内核文件相对获准写前字节出现非零变化 | **立即停批回呈**（越界）；只处置本批变化，不覆盖或回退06丙冻结差异 |
| `--dry-run` 行为变化 | 同上 |
| P3 证据一致性检查失败（`verify_consistency.py` 非 22/22） | **立即停批回呈**：本批不得触碰 P3 锚清单内任何文件 |

**回退锚（铁律 03 修订后配方：定向 patch 锚 + 建后立验；逐文件字节快照兜底）**，
锚目录 `docs/evidence/web-agent/delivery-import-l3-20261124/anchor/`：

1. **写前核对**：`git status --porcelain -- quantstudio/delivery/cli.py quantstudio/gui/tabs/delivery_tab.py tests/test_delivery_cli_commands.py`
   必须为空（三个已入库文件相对 HEAD 干净）。非空 ⇒ 存在他线未提交改动 ⇒ 同一文件混两方改动时
   **不得用 patch 锚**，停手上呈（铁律 03-B5）。
2. **写前字节快照**：§1 白名单内每个「修改」文件整份复制到 `anchor/before/<仓库相对路径>`，登记 sha256
   （写前态的直接证据；逐文件定向恢复优先，铁律 03-D）。
3. **改码后立即建锚并立验**：
   `git diff --output=<anchor>/diff-forward.patch -- quantstudio/delivery/cli.py quantstudio/gui/tabs/delivery_tab.py tests/test_delivery_cli_commands.py`
   （显式路径；禁用 PowerShell `>` 写 patch），登记 patch sha256；随即
   `git apply --check --reverse <anchor>/diff-forward.patch`，rc=0 才算锚可用，否则视同没有回退点、
   先从 `before/` 恢复再重建（铁律 03-C）。**锚未验不跑测试、不申报。**
4. **回退执行**：`git apply --reverse <anchor>/diff-forward.patch` 后逐文件 sha256 == `before/` 登记值；
   或直接以 `before/` 覆盖后比对。
5. **新增文件**（测试文件、`anchor/`、实施报告）回退＝删除。

**完整回退写域（J3-5）**——每个实际改动文件都有写前锚，不再只覆盖两份 Python 源码：

| 文件 | 类型 | 入库状态（2026-11-25 实测） | 写前锚 | 定向恢复 |
|---|---|---|---|---|
| `quantstudio/delivery/cli.py` | 修改 | 已入库，相对 HEAD 干净 | 字节快照 ＋ 定向 patch（建后立验） | patch 反向应用，或以快照覆盖后比对 SHA |
| `quantstudio/gui/tabs/delivery_tab.py` | 修改 | 同上 | 同上 | 同上 |
| `tests/test_delivery_cli_commands.py` | 修改 | 同上 | 同上 | 同上 |
| `specs/003-delivery-bundle-import/contracts/cli.md` | 修改 | 已入库，相对 HEAD 干净 | 字节快照 | 以快照覆盖后比对 SHA |
| `specs/003-delivery-bundle-import/quickstart.md` | 修改 | 同上 | 字节快照 | 同上 |
| `data/README.md` | 修改 | 同上 | 字节快照 | 同上 |
| `docs/evidence/web-agent/m2-p0-shared-20261120/API-CONTRACT.md` | 只追加 | **未入库**（`git status` 为 `??`） | 字节快照（`git diff` 不覆盖未入库文件） | 以快照覆盖后比对 SHA |
| `quantstudio/delivery/l3_text.py` | 新增 | — | 登记清单 | 删除 |
| `tests/test_delivery_confirm_levels.py` | 新增 | — | 登记清单 | 删除 |
| `docs/evidence/web-agent/delivery-import-l3-20261124/{IMPLEMENTATION.md,anchor/}` | 新增 | — | 登记清单 | 删除 |
| `CHANGELOG.md`、`README.md` | **本批不动** | 在 P3 冻结锚内 | — | P3 定稿后另立同步批，各自建锚 |

上表以外的任何文件出现改动即视为越界，立即停批回呈。

**事实更正（2026-11-24 实测）**：两文件已入库，且相对 HEAD `2901b08b` **无未提交改动**
（`git diff --quiet HEAD -- <两文件>` rc=0；最近提交分别为 `313ed050`、`386b85b4`）。
即当前「回退到 HEAD」与「回退到写前态」内容相同；裁定所指「HEAD 是旧态、还原会丢后续未提交改动」
在这两个文件上不成立。但实施时点的状态可能变化，故仍按上法以**写前态**建锚，不依赖 HEAD。

---

## 7 裁定事项与条件落实（2026-11-24 批量裁定：J3-R1～R4＝A）

| # | 事项 | 裁定 | 条件落点 |
|---|---|---|---|
| R1 | 确认失败码是否新增 L3 专用码 | **A**：沿用 `L2_REQUIRED`，级由 `[L3]` 标记承载（不改 `core/confirm.py`） | K1 → §2.1、§2.8、C3 / C8 |
| R2 | `--yes` 拒绝放在 CLI 壳层还是 `confirm.py` | **A**：壳层 | K2 → §2.2；K3 → §7.1 |
| R3 | GUI 是否补 recover 入口 | **A**：不补（登记不对称） | §2.7 |
| R4 | 自动化场景的豁免机制 | **A**：不提供 | §2.3 |

**K8（性质与开工闸门）**：本裁定为设计参数，**不构成实施授权**。J3 实施＝Codex 复核（针对 v5）
＋ K1–K6 落入方案（本版已完成）＋ 用户批准。Git 冻结、零生产接触、零真实 export / import 维持。

### 7.1 根治登记（K3，独立后续项，不在本批夹带）

| 项 | 内容 |
|---|---|
| 编号 | REG-J3-01 |
| 问题 | `core/confirm.py:66-67` `require_cli(yes=True)` 对 L3 直接放行——壳层拒绝是点修，共享层隐患仍在 |
| 处置批次 | P5，或下一次触及 `core/confirm.py` 的批次：改为 `allow_yes` 参数并全量回归；届时出新方案裁定 |
| 登记载体 | 本节。`docs/ISSUES.md` 现处 P3 锚清单冻结集（登记会打破 P3 一致性检查），正式载体待总调度指定后转登 |
| 编号 | REG-J3-02（J3-1） |
| 问题 | `import --dry-run` 不是物理零写：陈锁自愈（`import_kernel.py:423`）与数据目录写探测（`:433`）在演练返回（`:450`）之前执行 |
| 处置批次 | 下一次触及 `import_kernel.py` 的批次：演练时跳过陈锁回收，并把写探测定向到临时目录或改为只读判定；届时出新方案裁定 |
| 登记载体 | 本节。与 REG-J3-01 同受 `docs/ISSUES.md` 冻结限制 |
| 编号 | REG-J3-03（F20） |
| 问题 | 安装模式不备份数据根下已存在的同名文件：三件一律登记为「本次创建」，回滚时会被删除（`import_kernel.py:512–527、318–319`）。主库缺失而辅助库已在的数据根，辅助库会被直接替换。**已复现**：R5 隔离回归 19 例（现行内核 8 例红，全部红在 `PREIMAGE-LOST`），独审按同四条 pytest 命令独立重跑得同样 8 例（见 `n23-reg-j3-03-preservation-20261126/`） |
| 处置批次 | **本批**（用户已批准方案甲＝六步③，排在 J3、P4 之前）：安装模式下对已存在的文件同样走备份。方案与裁定见 `REG-J3-03-PRESERVATION-PLAN.md` §10 |
| 登记载体 | 本节 |
| 编号 | REG-J3-04（F19） |
| 问题 | 备份阶段失败与 recover 续做的替换失败都没有回滚包裹，异常直接上抛并留下 journal（`:498–527、628–630`） |
| 处置批次 | 同上；届时评估是否统一为结构化结果并给出恢复指引 |
| 登记载体 | 本节 |
| 编号 | REG-J3-05（F20） |
| 问题 | `gui/workers.py:699` 的文档串写「仅演练不写盘」，与 F14 不符。非用户可见文案，不在本批写域 |
| 处置批次 | 下一次触及 `gui/workers.py` 的批次顺手更正 |
| 登记载体 | 本节 |

### 7.2 既有契约勘误（J3-6）

`docs/evidence/web-agent/m2-p0-shared-20261120/API-CONTRACT.md:134–136` 写于 J3-R4 裁定之前，其中：

- 「L3：非 TTY 需 typed 参数/`--confirm-import`」——留了无人值守通道，已被 J3-R4＝A 取代：非 TTY 的 import 实跑与 recover 一律拒绝；`import --dry-run` 属 L1 演练例外（§2.3）；`--confirm-import` 从未实现，本方案也不新增。
- 「`--json` 输出 `{ok, code, exit_code, job}`」——与现行 `_emit_json`（`cli.py:44–56`）不符，实际为 `{ok, exit_code, subcommand, result}`。

处置：实施批在该文件 §3 末尾**追加**「后继勘误」段并指向本方案，不改写原行（保留历史）；本件 §2.8 为现行口径。

---

## 8 知识反哺检索留痕（铁律 21/22 · R1）

```text
知识反哺：[命中] DB-2026-0011（db/D4，2026-10-31）——--import-dir 指向包目录本身 vs 父目录易混；
          故 typed token 选用用户原值（强制注视目标），而非固定字符串
知识反哺：[命中] DB-2026-0013（db/D4，2026-11-01）——导出后写锁残留 1.7 小时；
          import 的确认文案明确「导入前自动备份、失败自动回滚」，避免用户因担心残留而绕过闸门
知识反哺：[命中] DB-2026-0009（db/D4，2026-10-31）——tmp_path 隔离仍污染生产目录；
          测试计划 C2/C10 断言「确认失败时内核零调用」= 零写盘
知识反哺：[命中] 铁律 18（iron-rules/18-纯增益审计.md）——本方案判定为新增检测型，须单列不混纯恢复型
知识反哺：[命中] 铁律 03（iron-rules/03-写前快照.md，2026-11-24）——脏树禁 stash create、改定向 patch 锚；
          回退点建后立验；逐文件定向回退优先；同文件混两方改动即停手——采纳为 §6（K4）
知识反哺：[无命中] L3 类型化确认在 delivery 场景的具体实现（检索面：knowledge/** 全族 + domain D4/D5）
```

**本轮沉淀**：`N/A（理由：方案修订轮无实施；「确认提示阶段 EOF/Ctrl+C 须由壳层捕获」「锚以写前态为准」两个模式待实施验证后再定条目）`

---

## 9 边界

- 本文件为**方案（v3 修订）**，零代码改动、零 Git 写；
- 未执行 delivery import/export/verify 任何操作（修订轮仅只读核对源码与 git 状态）；
- 未访问生产库、daemon、真实账户；
- 实施须经 Codex 复核（针对 v5）+ 用户批准（K8），且任务实例经总调度登记；
- **待审状态未变**：v5 与 v1–v4 同为 `PENDING_CODEX_REVIEW`；v3 已被复核退修、v4 被局部收，均不得视为已过审。

---

## 10 修订记录
- **v7（2026-12-02）**：仅 C12 基准定义与回退/读回界修正（原 v6 第 392、472 行）。「零新改动」基准由「相对干净 HEAD」改为「获准且重新钉住的当次写前在位字节」；回退/读回同界；不以 HEAD 干净或清洁工作树为前提。经发件箱 `214-out212-213-isolated-recheck-lease-and-placement-review.md` §4 静态核收，候选全 SHA-256 `581b3b222ac8988221ec0c1c5944c7722c141d95cb82264030150e9a2bb9d3b0`。v6 全文不动（`5cc6f1c87a400be2f5cac9f8b4dfcf5d0297e1839d19bd5e6b8132774a022b8d`）；本版除上述两行与版本头/本条外与 v6 逐字节一致。

| 版本 | 日期 | 内容 |
|---|---|---|
| v1 | 2026-11-24 | 初稿 |
| v2 | 2026-11-24 | 落实批量裁定 J3-R1～R4＝A 的附加条件 K1–K6：K1 错误码全文统一为 `L2_REQUIRED: [L3] …`（更正 v1 §2.2 示例的自造码，实施报告须注明）；K2 `--yes` 显式注册、专用文案、内核调用前拒绝；K3 根治项登记于 §7.1；K4 回退由「回退到 HEAD」改为定向 patch 锚＋写前字节快照；K5 回归纪律（撤销 v1「临时移除 venv 取干净基线」的建议）并更正两项既有失败的根因；K6 两侧 strip、首尾空格边界用例、提示文案、Ctrl+C / EOF 捕获。另补 F9–F12 源码事实与任务登记说明。零代码改动、零 Git 写 |
| v3 | 2026-11-24 | 补入规范文档同步白名单（`specs/003-delivery-bundle-import/contracts/cli.md`、`quickstart.md`、`data/README.md`；`CHANGELOG.md`、`README.md` 排在 P3 定稿之后）；补 F13「规范契约与实现不一致」；登记用户对 T-C 归属的裁定（扩大节点 23 职责）。零代码改动、零 Git 写 |
| v4 | 2026-11-25 | 按 `N23-J3-review.json` 六项退修：J3-1 演练副作用契约（§2.5 重写、`--yes` 检查移出演练分支、C17/C18）；J3-2 既有测试最小适配与计数口径（§1、§4）；J3-3 显示、确认、传参同一值（§2.1、§2.4、C13/C19）；J3-4 提示走 stderr 与 stdout 纯净（§2.1、§2.8、C16）；J3-5 完整回退写域（§6）；J3-6 文案对齐内核真实分支与旧契约勘误（§2.6、§2.7、§7.2、C20）。新增 `quantstudio/delivery/l3_text.py` 入白名单。另存新路径，v3 原件不动；零代码改动、零 Git 写 |
| v5 | 2026-11-26 | 按总调度 R2 局部收指示第 2 项：§2.3 重写为「非交互矩阵」，例外只属于 `import --dry-run`、`recover` 无例外；新增 §2.9（导入写域、十种运行形态的备份／回滚条件／失败结果、文案定稿）；§1 增补帮助文本与演练日志行两处改动；新增 C21–C23、F19–F20、REG-J3-03～05。另存新路径，v4 原件不动；零代码改动、零 Git 写 |
| v6 | 2026-11-27 | 按 REG-J3-03 独审通过后的用户第十节裁定对齐（`N23.REG-J3-03-07.approved-implementation`）：①文案定稿「实跑 import 的警示段」由「安装模式（主库不存在）直接创建、不做备份」改为「先创建」＋「安装模式下已存在的同名文件同样先移入 backup_import_<时间戳>」；②C20 的逐句断言同步改；③§2.9 导入写域与逐种表的安装行改为「纯安装 vs 安装＋预存件」两分支；④F20、§0B 第 4 行、§2.9 前言、§7.1 REG-J3-03 四处「读码所见，未复现」标签按 R5 隔离回归 19 例与独审独立重跑更正为「已复现」；⑤REG-J3-03 处置批次由「下一次触及该文件的批次」改为「本批」。另存新路径，v5 原件（`f93bb42a…`）不动；零代码改动、零 Git 写 |