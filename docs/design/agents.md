# Agents · 多 Agent 任务组

前台 Chat · 单层只读组 · LOCAL-02.4

[LOCAL-02.4](subagent.md#parallel) · [分支与调用约定](features-integration.md#contracts) · [现有委派契约](../spec/tools.md#delegate_task)

**目标**　在同一个父会话下，让探索和审查同时开始。用户能看到每项的归属、进度和证据，停止其中一项后仍能取回另一项的结果。

## 1. 单项与组的边界

| 范围 | 谁负责 | 保留的限制 |
| --- | --- | --- |
| 单项委派、审批等待、超时、按轮复用与补交 | 已有 [`plugins/subagent/`](../../src/coding_agent/plugins/subagent/) | 原 `delegate_task`、手动命令及旧日志继续可用，不把旧单项记录推断为任务组 |
| 组的成员顺序、并发名额、部分失败与取消 | [`plugins/agents/`](../../src/coding_agent/plugins/agents/) | 给宿主返回应启动和停止的成员，不能直接导入 `subagent`、创建会话或写父历史 |
| 角色、模型、权限与额度 | [角色解析](../../src/coding_agent/host/subagent_roles.py)、[安全计数](../../src/coding_agent/host/security.py) | 复用角色定义、端点授权与父子额度。组内成员仍为单层，不继承记忆、知识库或再次委派能力 |
| 节点先后、定时触发 | [工作流](workflow.md)、[调度](scheduler.md) | 宿主只把当前已就绪的一组独立任务交给 Agents |

普通与全屏 Chat 共用以下命令，示例中的任务文件需要在工作区内。每项指定 `item_id`、`task`、`role`，可选 `model`。成员名允许 1～64 个字母、数字、下划线或连字符，同组不得重复。组内不表达依赖。

```text
/subagents group start [{"item_id":"map","role":"explore","task":"在 entry.py 定位调用点"},{"item_id":"risk","role":"review","task":"在 calc.py 核对除零风险"}]
/subagents group
/subagents group show <组ID>
/subagents group stop <组ID> risk
/subagents group stop <组ID>
/subagents group deliver <组ID>
```

运行时可查看全组及成员进度，用组 ID 和成员名停止排队或运行中的成员，或用原命令 `/subagents stop <子会话ID>` 停止在途子任务。省略成员名会停止整组。证据格式为 `子会话ID#消息节点`。完成且已交付、未屏蔽的成员仍可用 `/subagents send <子会话ID> 消息` 追问。组查询保留第一轮的归属和结果。

组入口需要父会话具有 `delegate_task` 权限。关闭自动委派不影响手动启动。父会话处于只读、项目限定、禁用委派等原有禁止委派的模式时，组命令不提升权限。成员需要有效权限为只读，工具受父级和角色交集约束，最多包含 read、read_image、find、grep、ls。组没有审批入口，不提供后台、SDK、RPC 或模型自动发起能力。

## 2. 从一组意图到一次交付

1. **预检整组。** 拒绝空组、空任务、重复成员、不可用模型和越权角色。依据解析后的实际工具和权限判定只读。首版不并发执行写入、Bash 或未识别的插件工具。有任一非法项，整组不派发，列出对应成员。
2. **记录成员。** 宿主在取得父会话执行权后写入组 ID、声明次序与成员清单。每项分配独立调用 ID，绑定父会话、步骤、调用 ID、子会话及轮次。调用 ID 仅在同一步内唯一。首版只新建成员，不允许同一活动子会话同时接两项。
3. **有界执行。** `reconcile` 依次选出不超过空闲名额的成员，最多两项，宿主并发上限和剩余预算可进一步收紧。实际调用先按父级及角色额度预留。排队不消耗模型调用。仅剩一次请求时两项不能同时获得该额度。耗尽后停止新派发，保留停止与清理通道。
4. **按成员收集。** 每项独立完成、超时或取消。保留原始状态、停止原因、耗时和证据引用。重复的同一份结果只认一次，轮次或证据冲突转入待核对。对已屏蔽的结果只显示状态，不能从子会话重新拼出正文。
5. **单处写回。** 子任务并发，宿主串行保存各项证据，收尾时按声明顺序一次提交父历史。父会话增加一步，下一轮模型可读取该批结果。启动和汇总本身不会请求父模型或重复累计子模型 token。沿用原安全计数开关，启用审计或限额时每个实际委派计一次工具分发，模型及子工具按原调用预留并记录成员计数。

[回放器](../../src/coding_agent/host/session/delegation_log.py)保留 `direct_delegation`。新增的 `delegation_group` 版本 1 在父锁内一次记录组 ID、父步数和有序成员清单。每个新子会话保留 `group_member`、原始调用和只读上限。每条组结果附带 `member`，核对组、成员、父步数、调用、子轮次及证据。整停或撤权追加 `delegation_group_stop`，撤权时屏蔽正文。父批次完整快照必须与已记录的请求和结果逐项一致，遇到未知版本拒绝接续。

### 宿主调用

```python
from coding_agent.host import runtime as app
from coding_agent.host.session.store import SessionStore

store = SessionStore(config.session_dir)
parent = app.new_delegation_parent(config, store)
group = await app.send_group(parent, [
    {"item_id": "map", "role": "explore", "task": "定位入口"},
    {"item_id": "risk", "role": "review", "task": "检查边界值"},
], config, store=store)
history = await app.list_groups(parent, config, store=store, group_id=group["group_id"])
```

已有空闲父会话可直接传入其 ID。返回值包括 `group_id`、`step`、`status`、`reason`、`delivered`、`items`。前台输入监听器在运行期间可调用 `await app.stop_group(store, parent, group_id, item_id=None)`。规则入口为 `coding_agent.plugins.agents.api.reconcile(members, results, active=(), limit=2, cancel=(), cancel_all=False)`。传入有序的 `Member`、已核对的 `Result`、活动与取消成员，`limit` 为总名额。返回的 `Decision` 包含状态、应启动和停止的成员以及有序证据。

## 3. 中断与汇总规则

| 情况 | 对外结果 | 下一步 |
| --- | --- | --- |
| 所有成员均有有效成功证据 | `succeeded` | 交付有序结果及引用 |
| 有成功也有失败、超时或单项取消 | `partial` | 保留可用结果，工作流默认阻断依赖节点 |
| 无成功，存在失败或超时 | `failed` | 展示逐项停止原因，无自动重派 |
| 整组取消或全部取消 | `cancelled` | 先停队列，通知活动成员并等清理，保留已完成的证据 |
| 任一成员仍有未决操作或关联不完整 | `blocked` | 优先于其余判定，只核对日志，禁止自动重放 |

单项停止只作用于匹配的成员。父级终止或撤权时停止同组排队和在途任务，拒收迟到的审批决定，等待写入和清理完成。整组停止优先于部分成功，未决保护优先于整组停止。重新打开父会话时，先对账再显示，历史 ID 不能重新取得活动控制权。

重开后，未完成批次显示 `blocked`。仅当所有成员的结果记录已保存、缺少父批次完整快照时，才可显式使用 `group deliver`。宿主重新核对当前角色、模型、端点、工具权限、绑定及结果策略，不启动子会话。缺少结果、子工具未决或证据冲突均需人工核对。组内单项不能用 `/subagents deliver` 绕过整组检查。

## 4. 开发与验收

入口见[离线规则、宿主、Chat 和恢复测试](../../tests/coding_agent/features/agents/)与[真实 API 测试](../../tests/coding_agent/test_agents_live.py)。

- **组规则。** 输入 `map, risk, docs`，上限 2。先只派发前两项，`risk` 先完成释放名额，`docs` 才能启动。反序回传后列表仍为 `map, risk, docs`。重复交付、跨组 ID、错误轮次均不能污染父记录。
- **宿主联验。** 两组各有独立父会话。对第一组单停、整停、撤权和模拟写入中断，核对第二组不受影响。验证未知批次拒绝继续，旧的顺序委派、选角和复用回归通过。
- **真实 API。** 用两个只读角色分别找出受控工程中的调用点与缺陷。用请求起止记录验证重叠，核对返回路径与源文件、父子计数、停止后无新增请求。若请求没有重叠，只能确认任务完成。
- **扩展边界。** 后续对 `run`、SDK、RPC 分别测试显式启用、隔离查询、取消和无审批通道行为。并行写入需另验同路径冲突、资源隔离和结果合并，开发用 Git 工作树不能替代运行时隔离。
