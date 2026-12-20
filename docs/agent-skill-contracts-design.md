# 策略技能的日线接口与安装一致性修复方案

2026-12-13，框架流程第①步。以下为本地契约审查和待审方案。本次项目规则精简不授权变更编译器、回测、现行技能或平台放行判据。

## 知识反哺检索留痕

知识反哺：[命中] PD-2026-0022（PD/D3/knowledge/ptrade-deploy/PD-2026-0022.md，2026-12-13）。转换规则的历史调整不能替代技能审核。PD-2026-0012（PD/D2）记录早期改写历史，不能直接沿用为现行行为。

知识反哺：[命中] 日线信号口径（项目契约/历史行情/knowledge/contracts/data-caliber.md、api-semantics.md，2026-12-13）。遵守 D-1 与执行时点隔离。辅查 knowleage_base/11-方法论与工程体系/MOC-方法论与工程体系.md，按问题归属分开验证。

## 问题及证据

1. 技能正文第 498 行与 references/no-lookahead-rules.md 第 23 行统一要求三个接口传 include=False。本地 quantstudio/backtest/ptrade_api.py 第 1612、1891、1979 行中，仅 get_history 和 get_history_batch 接受 include。对 get_price 依实际定义做 Python 参数绑定会报 unexpected keyword argument 'include'。该接口通过 end_date、前一交易日及回调时点等条件确定窗口，不能只替换关键字。未取到对应平台外部文档，以下基于本地源码和已归档契约，不推断外部平台表现。
2. 技能 scripts/validate_agent_strategy.py 的 NO-LOOKAHEAD-INCLUDE 分支仅直接处理 get_history 和 attribute_history 的 include 关键字，未覆盖批量调用和 get_price 的日期语义。独立的 fq 检查不能替代这项检查。当前只能确认这一分支的覆盖差异，尚未证明存在实际交易结果偏差。
3. 仓库版和本机安装版 56 件中 4 件不同。仓库转换器保留 is_trade，但两份技能签名表仍列入 local_only_symbols。已安装的校验器多出 LIMIT-CHECK-EXPLICIT-DATE 与 LIMIT-CHECK-SAMEDAY 两项检查。后者按窗口端点判断，不能直接推断任一回调当日。

复核可用 `python -B scripts/check-strategy-skill-sync.py`。只读比较两处受信任的静态目录，当前退出 1 表示发现差异。目录缺失或范围异常退出 2，不视作一致。逐件摘要见 [skill-diff.json](evidence/agent-rules-b-20261213/skill-diff.json)，SHA-256 为 `1310456abb1951e1cef16e6a6e35982679cdde23be4286fb429202d410f7c619`。参数绑定见 [binding.json](evidence/agent-rules-b-20261213/binding.json)。

## 分开实施与验收

| 范围 | 建议 | 必须验证 |
|---|---|---|
| 日线说明纠偏 | 保留 D-1、前复权、当日快照只作执行判断等要求。支持 include 的接口按签名使用。get_price 按截止日期和真实返回行核验。同步项目 17、技能正文及引用文档，不改回测数据路径 | 参数绑定、指定和默认截止日、跨节假日、开盘与收盘、无前日数据、count 分支 |
| 信号静态检查 | 新增检测型。先用隔离样例记录实际漏检，再按接口签名处理位置参数、关键字、动态表达式与批量调用。未知时不声称安全。保留既有分钟例外和专用 API 规则 | 合规及违规对照。含批量日线 include=True、get_price 传非法参数、取到 D 日的信号、已完成分钟回调和执行层原始快照 |
| 技能分叉 | 保留 is_trade 当前 BLOCK，分别记录文档、转换器、校验器与目标版本的证据。保留安装版原件和两项日期保护，先验证其误报和漏报，再形成共同来源 | 手工与自动调用、旧版合法调用、check_limit 参数省略和按交易日取值、两版并行对照。quick_validate 及文件 SHA 仅证明结构和字节，另需运行验证器回归 |

三项影响审计。纠正文档可能改变生成方式，新增检测可能改变违规样本的判定，分开审查。不得改具体策略、撮合、信号或取数行为。保留其他功能，性能与精度用既有回归及黄金样本对照，不预判通过。实施前按 01、07、16、18、20、21、22 完成相应查询和独审，变更后核对 README、docs/strategy_toolbox.md、docs/prompt_engineering.md 及相关 Skill 和 Schema。按 07 做六策略重转和相关回归。

对静态检查无法判明的动态表达式，单列未证实样本，记录调用位置、回调时间、传入参数和返回数据最大交易日，经隔离行为验证及独审后再判。不得用静态未命中替代通过证据。

若合规策略被误拒、原有 BLOCK 被解除、任一例外扩宽、行为或黄金结果出现未经批准的偏差，停止发布。保留各版本独立前像，按已确认范围回退，重新复核证据。安装、Git、外部平台操作均不随方案自动授权。
