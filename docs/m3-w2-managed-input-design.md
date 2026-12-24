# 受管 W2 消费与离线验真

[SDD-SYNC: v1.6 SPEC-W2-CONSUME-001] 本候选仅面向获批隔离运行根。离线登记不提供生产授权。设计依据为专项规范 §4.2、§5.1、§6.2、§7、§8 和 e1033 定稿。

## 范围与入口

仅由受控启动器注入 QS_W2_ROOT、QS_W2_SNAPSHOT_SHA256、QS_W2_ACTOR。运行根和仓库物理隔离。启动器应隔离用户、锁定登记与环境、禁止外联并提供只读对象库。任一挂载参数存在即启用受管检查。snapshot.json 按外部批准摘要验原字节，任务号不能拼接路径。inputs、credentials、db、packages、export、configs、delivery、audit 各自独立。未挂载的历史环境不得接触受管文件。

CLI 使用 deploy @registered --managed-task ID，部署另需 --confirm-managed，诊断用 --ack-degraded 在交互展示后仅记知悉。PyQt 本页受管任务核验与部署确认分开。Web 延用 POST /api/deploys/ptrade 与 X-Confirm，动作 inspect、ack_degraded、deploy 的字段分别严格限定。知悉不建单，确认同一展示事件按独占文件复读。审计失败仍禁止部署。事件只在本进程保留，过期或重启后须重新展示。

## 验收和回退

独立核验双提交对象、七件输入、运行凭据、报告与明细、原始第一跳 GEN、新鲜度、v1.5 清单、索引和回执。仅通过件进入严格 P0–P6。合法降级返回 HANDOFF_DEGRADED_BLOCKED，HTTP 409、退出码 3。无效件返回 ARTIFACT_INTEGRITY_FAILED，HTTP 409、退出码 9。历史未挂载保留原策略。三端实机另附原始证据，静态检查单列受管分母。失败停用候选入口、隔离原件，保留审计与输出，禁止降级重试或自动回滚。

知识反哺：[命中] PD-2026-0019（D3/knowledge/ptrade-deploy/PD-2026-0019.md）。采用真实第一跳和旁挂 GEN，新鲜度在验真与原 P0 均复查。变更增加受管文件及提交核验开销，未改回测执行、撮合与精度。发布文档与同步另窗处理。
