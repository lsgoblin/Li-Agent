# 插件服务与依赖设计

**服务设计** · [服务接口与配置](../spec/harness-services.md) · [HAR-11](plugin-harness.md#har-11-插件服务与依赖管理)

[总体设计](harness-refactor.md) · [选择规则](#selection) · [作用域](#scopes) · [执行约束](#execution) · [验收用例](#verification)

当前 [PluginContext](../../src/coding_agent/plugin_runtime/context.py) 支持工具、命令、提示、事件、钩子、生命周期、配置、存储和 UI 等能力。[register_plugins](../../src/coding_agent/plugin_runtime/api.py) 校验后同步调用 `register(ctx)`。可信宿主通过 [Service](../../src/coding_agent/plugin_runtime/profile.py) 另行描述服务和依赖，用户可用 [profiles.toml](../product/manual.md#harness-profile) 选择内置实现。

## 1. 如何选择扩展方式

| 场景 | 使用方式 | 消费者收到什么 |
| --- | --- | --- |
| 本轮用哪个循环推进 | 单选服务 | 一项符合循环接口的实现 |
| 可选哪些模型协议 | 按协议登记多个提供者 | 只取得与当前目标协议匹配的适配器 |
| 模型能调用哪些工具 | 多项贡献 | 经过来源校验、权限过滤和会话绑定的工具表 |
| 记录工具完成耗时 | 事件订阅 | 只读事件副本。观察者异常不撤销已提交的结果 |
| 插件要求拒绝一次工具调用 | 决策钩子 | 只能收紧宿主许可。检查失败或未明确允许时拒绝，取消向上传播 |

服务工厂只能从注入映射中取得声明过的依赖。协议适配器只取得该目标的模型参数。宿主自身的工作区、预算与存储操作依然可以使用配置和后端。受控入口在没有事件观察者时也要完成权限检查。

<a id="selection"></a>
## 2. 服务声明与选择

**插件身份与服务名分开。** 插件 ID 标识插件，服务名标识调用接口。一个插件可提供多个服务，多个插件也可提供同一接口。宿主核定来源、入口指纹和授权，不能仅凭 ID 信任实现。现有 [PluginDescriptor](../../src/coding_agent/plugin_runtime/types.py) 的 `api_version` 约束注册协议，服务接口的主版本须与消费方声明一致。

| 服务字段 | 解释 | 例子 |
| --- | --- | --- |
| `plugin_id`、`name`、`version`、`scope` | 插件身份、接口名、接口主版本和作用域 | `builtin.loop.serial`，`loop`，1，应用级工厂 |
| `requires` | 需要的服务名称，当前消费者统一要求版本 1 | 默认上下文需要 `context.policy` 和 `context.summary` |
| `optional` | 未登记时可以省略的依赖 | 服务存在但版本不兼容时仍须拒绝 |
| `create`、`activate` | 同步工厂和可选的异步轮次资源 | 预览只创建声明，执行时才取得资源 |

### 一份可核对的装配样例

下表列出部分内置实现。项目插件没有覆盖核心服务的权限。

| 插件 ID | 提供接口 | 实现标识 | 生效条件 |
| --- | --- | --- | --- |
| `builtin.loop.default` | `loop@1` | `default` | 用现有 `agent_core.loop.run` 实现 |
| `builtin.model.openai` | `model.openai@1` | `openai` | 当前目标使用 OpenAI 兼容协议 |
| `builtin.model.responses` | `model.responses@1` | `responses` | 当前目标使用 Responses 协议 |
| `builtin.session.disk` | `session_store@1` | `jsonl` | 持久会话，工作区与存储目录合法 |
| `builtin.session.memory` | `session_store@1` | `memory` | 明确要求临时会话 |

把以下 TOML 放在用户目录的 `.coding-agent/profiles.toml`。模型别名、请求模型名、协议和端点继续由现有模型配置决定。

```toml
[profile.terminal]
loop = "builtin.loop.default"
session_store = "builtin.session.disk"
preset = "coding"

[profile.terminal.models]
openai = "builtin.model.openai"
responses = "builtin.model.responses"
```

例如同一个终端会话从 `openai` 切到 `responses`，先用目标适配器校验历史，必要时确认跨端点传输。成功后下一轮才使用新适配器。未列出的协议沿用内置实现。显式指定不可用的提供者时停止对应操作。

### 解析和发布顺序

1. 仅读取静态描述，校验标识、来源、版本和启用条件。现有插件缺省没有服务声明，保持原有注册语义。静态发现不加载工具实现、不启动 MCP。
2. 按操作确定根依赖。离线查看只需可读存储和展示能力，恢复执行另行验证目标工作区与会话限制。宿主保留既有默认值，显式指定且不可用的实现不得静默回退。
3. 校验工作区、来源和授权，再确认服务与版本。相同插件 ID、同一作用域同一实现键重复、单选接口有多个候选却无唯一选择时拒绝。报告消费者、所需接口、候选来源与冲突原因。
4. 仅解析可达依赖，先提供者后消费者。同级按声明顺序稳定处理。可选依赖缺失按声明降级，存在时参加版本、作用域和循环检查。发现 `A → B → A` 时输出完整路径，在激活前停止。
5. 在候选集合内完成注册和激活，成功后一次发布。注册可以撤销，资源获取要登记释放方法。部分失败或取消时先撤销可调用入口，再逆序清理已取得的资源。不把失败的候选暴露给调用者。
6. 空闲重载时重验来源与授权。旧实例只在同一工作区、配置相容且仍获授权时可沿用。已撤权的旧实现不回退，必需服务不可用时拒绝相关操作。诊断只含脱敏标识与原因。

### 兼容现有预设和历史

启动组合先确定允许使用的服务。会话预设再从业务插件和工具中取子集。例如 `minimal` 的 `enabled_plugins` 只列 `builtin.filesystem`，仍然需要模型和循环服务。不能用这一名单过滤宿主的必需服务，也不能通过增加服务恢复被禁用的工具。未提供启动组合时，默认实现与原有选择一致。

[预设摘要](../../src/coding_agent/host/presets.py)已包含启用的内置插件和来源。服务目录与业务贡献分开登记，避免新增默认服务后所有旧摘要一起改变。用真实旧记录核对摘要与审批标识。涉及权限、端点或执行语义的替换若无法证明兼容，保留只读打开并拒绝继续执行。需要持久化新字段时先定义版本迁移，不能静默重算或清空旧绑定。

<a id="scopes"></a>
## 3. 作用域与所有权

| 生命周期 | 可持有 | 结束条件 |
| --- | --- | --- |
| 应用 | 可信服务目录、无状态工厂、默认组合 | 宿主退出。不得捕获某次会话的工具执行权 |
| 工作区 | 当前项目的扩展实例、技能目录、来源与配置指纹 | 切换项目、授权失效、重载替换或原所有者关闭 |
| 会话 | 存储身份、绑定模型与预设的只读信息 | 会话解绑。写入权只在实际持锁期间有效 |
| 一次用户操作 | 选定的循环、模型适配器、工具声明、执行绑定与本轮资源 | 完成、暂停、异常或取消。先撤销调用权，等待在途清理，再释放资源 |
| 一次模型步骤 | 插件临时存储、该步请求和工具调用标识 | `turn_end` 观察结束后撤销旧绑定，异步遗留任务不能读到下一步状态 |

长生命周期实例不得保存短生命周期实例或其回调。需要跨作用域时，由宿主在较短作用域内创建并注入操作。借用的扩展、显式传入的存储由提供方释放。会话存储上下文先取锁再绑定，结束时先撤销绑定再解锁。不要把 [turn_state](../../src/coding_agent/host/storage.py) 的清理时机扩大到整次用户输入。

<a id="execution"></a>
## 4. 各项服务可替换到什么程度

### 模型请求

- **选择与校验。** [配置](../../src/coding_agent/host/config.py)保留模型别名、请求模型名、服务商、协议、端点和图片支持判断。[switch_model](../../src/coding_agent/host/runtime.py) 持锁检查目标历史兼容性和跨端点确认，再写入选择。拒绝时原选择与历史不变。子角色及未决会话继续受原绑定限制。
- **主请求与摘要。** 主任务、子任务、自动摘要、手动压缩、分叉和切换分支摘要按目标解析同一套协议。宿主区别记录 `main`、`summary`、`branch_summary`，保留授权、预算、审计和流关闭。切换分支摘要只读取同工作区、同端点的合格消息组。摘要不能覆盖完整历史或重复计量。
- **目录与探测。** [模型目录](../../src/coding_agent/plugins/entry/model_catalog.py)与 `refresh_efforts` 单独声明可选能力。档位探测遵守授权、额度和审计，不附带会话正文。适配器没有探测能力时给出明确诊断。

### 循环、工具与上下文

默认循环仍按完整响应调度工具。只有已授权的执行入口可以产生副作用。宿主在执行入口校验调用所属批次、执行前记录与当前权限，执行前记录失败时工具调用次数必须为零。保留 [runner](../../src/coding_agent/host/runner.py) 的日志和检查点回调，并验证遗漏回调的替代循环不能越过执行入口。满足这项验证前只启用内置默认循环。

工具可并行完成，写入按原调用顺序配对。`tool_end` 用于展示。审批只接受[已验证的决定](../spec/approval.md)，批准后仍须核对来源、参数、工作区和待批标识。上下文服务只变换发送视图，宿主检查消息分组、预算、来源与授权是否仍有效。

### 存储与恢复

[磁盘存储](../../src/coding_agent/host/session/store.py)与[内存存储](../../src/coding_agent/plugins/session/memory/store.py)共用历史规则。替代后端需支持锁、执行前记录、检查点、审批绑定、累计计量、只读回放及未决状态检查。[安全账本](../../src/coding_agent/host/session/security_log.py) 通过后端的 `security_transaction` 原子更新父子预算与审计记录。

恢复沿用原后端与日志格式。不可用时明确报告原因，禁止自动创建同名空会话。检查旧 v1 快照与 v2 增量记录的读取、损坏记录拒绝和原有写入限制。存在 `requires_approval`、`no_progress` 或 `interrupted_tools` 时，普通恢复保持拒绝。未知副作用禁止重放。只读历史不调用模型或业务插件。

<a id="verification"></a>
## 5. 验收用例

下表给出验证场景和既有对照入口。服务依赖和替换测试分别见[服务解析](../../tests/coding_agent/plugin_runtime/test_services.py)、[启动组合](../../tests/coding_agent/harness/test_profiles.py)和[执行保护](../../tests/coding_agent/harness/test_logged_tools.py)。

| 输入或故障 | 必须观察到的结果 | 对照入口 |
| --- | --- | --- |
| 必需提供者缺失、接口版本冲突、双重绑定、循环依赖 | 报告具体依赖路径，相关模型与工具零执行 | [插件注册](../../tests/coding_agent/plugin_runtime/test_registration.py) |
| 激活一半取消、撤权后重载失败 | 清理各一次，无半发布状态或失效回调复用 | [构建](../../tests/coding_agent/harness/test_builder.py) |
| 更换协议、历史工具调用不兼容、跨端点未确认 | 选择不变，正文未发送 | [模型适配](../../tests/coding_agent/test_providers.py) |
| 普通输入发生多步工具调用和摘要 | 主请求与摘要分别计量，原始历史与累计步数保留 | [摘要批次](../../tests/coding_agent/test_summary_batches.py) |
| 替代循环漏记执行前日志或重复使用旧绑定 | 工具零执行，不能重复消耗审批 | [执行绑定](../../tests/coding_agent/harness/test_execution.py) · [审批](../../tests/coding_agent/test_approval.py) |
| 工具可能执行成功后检查点写入失败 | 恢复时保留待核查状态，不重复写文件或执行命令 | [会话恢复](../../tests/coding_agent/test_session_recovery.py) |
| 内存与磁盘切换、跨会话插件访问、遗留异步任务 | 临时状态不落盘，不可读到别的会话或下一步状态 | [插件存储](../../tests/coding_agent/plugin_runtime/test_storage.py) |
| 新增同类提供者与工具各一个 | 只新增实现、声明和选择配置，无需修改消费方分支 | [依赖检查](../../tests/architecture/test_dependencies.py) |

离线故障注入验证拒绝、配对和清理。涉及实际模型行为时，另用真实 API 验证工具调用、摘要、审批接续和多轮恢复，保留请求用途、停止原因、调用次数及工作区结果。只记录可复核且已脱敏的证据。
