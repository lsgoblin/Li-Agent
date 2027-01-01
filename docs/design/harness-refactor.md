# Li-Agent 三层架构与插件化重构

**设计与实现** · 源码基线 `7a83d18` · 分支 `codex/refactor-harness` · [实际服务接口](../spec/harness-services.md)

**目标是让同一套代码按配置组装出不同的 Agent。** 三个 Python 包约束代码的依赖方向。插件声明能提供什么、需要什么，由应用在启动和每轮开始前选择实现。新增一个模型适配器、切换一个循环、关闭一项功能，都应该有明确且可测试的修改范围。

[现有实现](architecture.md#入口与数据流) · [服务设计](plugin-services.md) · [分步迁移与验收](../product/roadmap.md#harness-refactor) · [基线记录](../history/log-20270101-harness-baseline.md)

**后续设计。** HAR-R0～R6 的[交付记录](../history/log-20270101-harness-refactor.md)覆盖服务替换与执行保护。HAR-R7～R15 拟继续收拢各功能的实现，见[独立插件设计](plugin-packages.md)与[Todo 试点](plugin-todo-pilot.md)。下文描述第一阶段的现有分工。

<a id="starting-point"></a>
## 1. 先看一次真实调用

[AgentBuilder](../../src/coding_agent/host/builder.py) 在工作区和预设确定后解析依赖。[AgentRuntime.turn](../../src/coding_agent/host/lifecycle.py) 在每轮打开所选服务。[app._execute](../../src/coding_agent/host/runtime.py) 将本轮循环、模型流和已绑定的工具交给 [run_turn](../../src/coding_agent/host/runner.py)。以下比较重构前后的调用位置。

| 基线中的职责 | 重构后的分工 | 保留的行为 |
| --- | --- | --- |
| `app._configured_stream` 选择协议，`switch_model` 另外检查历史 | 同一个模型适配器提供流和目标协议的历史检查 | 端点确认、图片校验、摘要计量、失败时维持原选择 |
| `app._execute` 直接传入 `agent_core.loop.run` | 宿主注入唯一选中的循环，并只交给它受控的模型与工具操作 | 受保护暂停、执行前日志、按请求顺序配对、取消收尾 |
| [内置命令](../../src/coding_agent/host/commands.py)接收完整配置和存储，[Review](../../src/coding_agent/plugins/review/plugin.py) 导入预设实现 | 命令提交切换意图与草稿，应用校验并执行 | 已绑定的会话不被覆盖，草稿由用户发送 |
| 应用与入口分别构造磁盘或内存存储 | 先解析存储工厂，再打开会话。显式传入的存储保持原所有权 | 离线查看、锁、日志回放和临时会话隔离 |
| [轮次构建](../../src/coding_agent/host/lifecycle.py)和[执行绑定](../../src/coding_agent/host/capabilities.py)都识别具体工具 | 插件提供声明与绑定方法，宿主集中维护可信来源和限制 | 预检、提示、模型工具表和实际分发共用同一份能力 |

沿用 [DeepSeek Harness 的组合思路](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/architecture.zh.md#cordis)，让默认模型、循环、工具注册表、会话后端和交互入口也有可替换的提供者。Li-Agent 继续使用 Python 和已有异步执行路径。底层包无需引入 Cordis 或读取插件配置。

<a id="layers"></a>
## 2. 三层放实现，应用层装配

```text
代码依赖
coding_agent ──► agent_core ──► agent_ai
coding_agent ─────────────────► agent_ai

运行时组装
启动配置 → 选择可信服务 → 打开会话 → 核验预设与本轮授权
  → 绑定工具与提示 → run_turn → 以受控模型流和工具执行一轮
                       ├── 检查点 → 持久化
                       └── 运行事件 → 展示与观察
```

| 实现位置 | 模块提供什么 | 边界如何检查 |
| --- | --- | --- |
| `agent_ai/` | 协议编码、历史兼容、模型事件、分词和重试辅助 | 可直接构造适配器，不导入运行时、应用和插件上下文 |
| `agent_core/` | 通用状态、工具类型、事件、默认循环和工具注册表实现 | 只依赖模型协议和传入的操作。循环无需知道 Review、MCP、Bash 或委派角色 |
| `coding_agent/` | 入口、工作区与会话、插件注册、权限检查和编程功能 | CLI、SDK、RPC 和评测复用应用操作。功能模块不互相导入 |

### 应用层内部如何分工

应用层按职责组织。依赖方向由[静态测试](../../tests/architecture/test_dependencies.py)核验。

```text
coding_agent/
├── app.py             公开操作，协调持锁、重新校验与提交
├── config.py          解析宿主设置与来源，提供按需配置
├── plugin_runtime/    声明校验、依赖解析、注册、激活和撤销
├── harness/           构建工作区与单轮能力，连接服务、策略和检查点
├── builtin/           官方插件入口，绑定底层实现并发布贡献
├── features/          跨轮业务判断，如子会话复用与交付资格
├── tools/             参数校验、执行与工具结果转换
├── core/              会话记录、审批、上下文和文件访问等实现
├── prompts/           按授权结果组装系统提示
└── cli/、sdk.py       输入输出及各自的连接、会话句柄
```

例如增加一个模型协议，适配和历史检查放在 `agent_ai/`，官方插件在 `builtin/` 发布提供者，可信配置选择它。`agent_core` 不导入插件，`app.py` 不增加协议分支。增加一个普通只读工具时，复用工具注册接口即可。只有需要独立业务状态或多步规则的功能才进入 `features/`。

**最小宿主保留四项责任。** 确定可信来源并装配依赖，界定工作区与会话身份，控制有副作用的操作，维护状态提交和恢复顺序。实现可以替换，替换者必须通过相同的行为检查。进程内 Python 扩展仍须完全受信，传入窄接口不能构成沙箱。

<a id="composition"></a>
## 3. 配置如何产生一个 Agent

启动组合（profile）由可信宿主选择，决定入口和可用的服务实现。现有 [AgentPreset](../../src/coding_agent/host/preset_binding.py) 决定某个会话使用哪些能力。项目可选的预设只在宿主授权内生效，不能指定任意 Python 入口或替换审批与存储实现。

| 例子 | 服务与入口 | 预设和最终效果 |
| --- | --- | --- |
| 终端编程 | CLI、默认循环、按当前模型绑定的适配器、磁盘存储 | `coding` 沿用原配置的启用条件和审批策略 |
| 只读审查 | 与终端编程共用服务 | `review` 最多提供 `read`、`grep`、`find`、`ls`，注入审查指导 |
| 临时最小会话 | SDK、默认循环、显式内存存储 | `minimal` 只允许 `read`，不得给临时会话补建磁盘历史 |
| 离线查看历史 | 会话读取与展示 | 无需模型、工具执行器或业务扩展。不能借查看操作恢复未决批次 |

下面是**宿主处理已有会话的伪代码**。`resolve`、`bind_turn` 等名称只表达职责，现有 CLI 和 SDK 不提供这些接口。

```python
async def execute(request, profile, trusted_providers, supplied_store=None):
    services = resolve(profile, trusted_providers)
    async with services.open_or_borrow(supplied_store) as store:
        async with services.bind_turn(store, request) as turn:
            return await run_turn(
                request.task, store, turn.state, turn.capabilities,
                run_loop=turn.loop, raw_stream=turn.model.stream,
                tools=turn.authorized_tools, **turn.callbacks,
            )
```

1. **启动。** 宿主按请求类型解析必要服务，拒绝缺失、冲突和循环依赖。只查看历史时走单独的只读路径。
2. **打开或新建。** 旧会话从记录取得工作区、模型和预设，新会话从已核验的请求取得初值。输入预检可提前计算声明，不签发执行权限。
3. **绑定一轮。** 在对应锁和作用域中绑定具体操作。模型可见的工具和系统提示来自同一份声明。本轮能力可以因撤权失效，运行中不追加新授权。
4. **执行。** 由宿主提供计量后的流和受控工具入口。先确认执行前记录，再运行工具，按请求顺序写入稳定结果。通知监听器无法代替持久化。
5. **退出。** 先撤销新增调用的执行权，等待在途写入并清理资源，然后解除会话绑定和释放锁。借用的实例由原所有者释放。下一轮才使用成功发布的新组合。

入口仍有不同的会话生命周期。[SDK](../../src/coding_agent/sdk.py) 需要保留会话创建成功后的 ID，即使后续模型请求失败。[RPC](../../src/coding_agent/plugins/entry/rpc/rpc.py) 以 `run_start` 更新连接绑定，预检失败保留原会话。两者共用应用操作，不能用统一的“整轮成功才绑定”规则替代这些行为。

<a id="review"></a>
## 4. 用两个改动检验设计

### 更换循环时保留调用接口

用 `agent_core.loop.run` 注册默认提供者，再用测试提供者记录同一组受控调用。切换配置时应只改变被选中的循环。预检结果、消息配对、日志顺序、计量口径和取消清理必须相同。若替代循环能绕过 `before_tools` 直接调用有副作用的工具，先收回裸执行入口，再开放循环替换。具体反例见[服务验收](plugin-services.md#verification)。

### 关闭 Review，不留能执行的入口

| 步骤 | 插件提供 | 宿主负责 |
| --- | --- | --- |
| 用户输入 `/review src` | 解析范围，返回请求使用只读预设的意图和审查草稿 | 核验命令来源、启用状态与当前会话能否切换 |
| 应用接受 | 提供预设对应的提示段与草稿 | 切换成功后才更新界面，等待用户手动发送 |
| 切换被拒绝 | 不再产生后续动作 | 配置、会话和原草稿保持不变，不调用模型 |
| 空闲时禁用 | 撤销命令和条件提示 | 新请求无法取得旧回调。已绑定只读会话若缺少必需插件，拒绝继续执行，保留查看能力 |

同名外部命令返回相同数据，也不能触发受保护的切换。保留现有外部命令协议，按来源和授权区分可申请的操作。

<a id="features"></a>
## 5. 五个功能如何接入

[五模块设计](features-integration.md#contracts)描述业务输入输出。下表规定宿主与插件的分工。目前接入的是 Agents、Memory 和 Knowledge，Workflow 和 Scheduler 保留设计，见[模块计划](../product/roadmap.md#feature-plan)。

| 功能 | 业务模块给出的结果 | 宿主保留的操作 |
| --- | --- | --- |
| [Agents](agents.md) | 可派发的成员、取消范围、有序结果 | 绑定父子轮次、审批、预算预留、提交交付 |
| [Memory](memory.md) | 记忆候选、冲突、召回或遗忘建议 | 按项目读取、校验版本、确认写入、发送前复查撤权 |
| [Knowledge](knowledge.md) | 排序后的片段及来源引用 | 校验授权来源、版本与输入预算，阻止失效引用进入请求 |
| [Workflow](workflow.md) | 可继续的节点与受阻原因 | 校验证据、派发、保存进度，缺少必需执行能力时停止该节点 |
| [Scheduler](scheduler.md) | 应当触发、跳过或核对的实例 | 认领实例、绑定一次运行、恢复对账与停止 |

时间触发工作流时，Scheduler 只交出到期实例。宿主认领后把定义和快照交给 Workflow，再根据节点类型请求单任务或任务组服务。各模块只取得所需事实，不能把其他模块的内部记录当作授权。父子任务沿用同一套执行协议，子级不自动继承项目扩展和私有数据。

<a id="rollback"></a>
## 6. 切换失败如何回退

每一步只切换一个可识别的入口。先对比纯计算结果，再用独立工作区验证真实执行。禁止在同一会话双写、重复发模型请求或用旧实现补跑副作用不明的工具。出现权限扩大、审批标识漂移、累计计量变化、未决记录消失或工具顺序变化时，停止发布新组合并保存脱敏证据。

未执行的请求可以在重新授权后选择上一套兼容组合。已开始执行的批次按原日志处理。遇到中断工具、待审批或无进展保护，沿用[恢复与审批规则](../spec/approval.md)，不得通过重启或更换插件绕过。涉及日志格式变更时另行定义兼容与回退步骤，首批迁移沿用现有格式。
