# 功能模块与业务代码解耦方案

> 本文保留 `cd5f6c5` 时期的历史设计，文中的旧路径和“当前”均指当时基线。源码链接指向现行对应实现。已落地的边界见 [D41](decisions.md#d41) 与[项目架构](architecture.md)。

**当时建议**　保留 `agent_ai`、`agent_core`、`coding_agent` 三包和一套执行循环。`app.py` 直接协调用户操作，功能规则放回所属模块。取消 D31 拟增的 `application/` 及其五个操作文件。以下是设计目标，尚未改动源码。参见[当前架构](architecture.md)和[决策 D32](decisions.md#d32)。

**验收看修改范围。** 例如调整子会话复用资格，应当只改 `features/subagent/tasks.py` 和相应测试。若还得改 Chat、工具声明、日志回放或审批执行，就需要重新检查边界。涉及记录格式或权限变化的需求单独评估。

[现状证据](#evidence) · [目标结构与文件增减](#boundaries) · [四条调用链](#flows) · [状态与兼容](#state) · [迁移与验收](#migration)

<a id="evidence"></a>
## 1. 哪些地方需要拆开

基线为 `cd5f6c5`。按[现有架构测试](../../tests/architecture/test_dependencies.py)解析 `src/` 下 158 个 Python 模块，顶层三包的静态依赖方向成立。下表中的问题多数无法由导入检查发现。例如把整个会话存储当参数传入插件，插件无需导入存储类就能写会话。

| 现状与证据 | 改一处会牵动什么 | 目标归属 |
| --- | --- | --- |
| [内置命令分发](../../src/coding_agent/host/commands.py)传入完整配置和存储。[plan](../../src/coding_agent/plugins/plan/plugin.py) 写会话，[review](../../src/coding_agent/plugins/review/plugin.py) 导入预设实现，[todo](../../src/coding_agent/plugins/todo/plugin.py) 取锁 | 添加命令要理解锁、预设和当前会话能否修改 | 内置插件描述请求，应用执行会话操作 |
| [Chat](../../src/coding_agent/plugins/entry/terminal.py) 的 `check_open` 解释委派记录，`resolve_preset` 合并权限，`run_shell_shortcut` 直接调 Bash。[应用入口](../../src/coding_agent/host/runtime.py) 又负责恢复、工作区和审批 | 修改停止条件或授权策略要逐个排查入口 | 应用分别判断能否查看和能否执行，宿主统一核权 |
| [应用入口](../../src/coding_agent/host/runtime.py) 的 `_delegate_task`、`send_child`、`deliver_child` 处理轮次和交付。[子任务模块](../../src/coding_agent/plugins/subagent/tasks.py) 的 `append_delivery` 直接改父消息、步数、用量并保存 | 改补交规则可能改变父会话计数和恢复行为 | 功能判断资格并给出交付内容，宿主执行受保护的状态转换 |
| [轮次构建](../../src/coding_agent/host/lifecycle.py)、[执行表](../../src/coding_agent/host/capabilities.py)、[执行权限](../../src/coding_agent/host/permissions.py) 各自判断具体工具或来源 | 新增工具要同步检查可见性、实际分发、图片返回和清理例外 | 宿主维护可信策略，轮次与每次执行共用 |
| [磁盘会话](../../src/coding_agent/host/session/store.py)和[内存会话](../../src/coding_agent/plugins/session/memory/store.py)的 `claim` 同时建立插件存储上下文。快照字段和[审批标识](../../src/coding_agent/host/session/approval.py)依赖 `AgentState` 的结构 | 调整锁会影响插件存储权限，新增运行态字段可能改变旧日志及待批请求 | 锁与授权分开管理，显式定义持久化和审批各自的字段 |

此外还有三组模块相互可达。[基线记录](../history/log-20261230-module-boundaries.md)列出具体模块和检查口径。文件长度只用于定位阅读入口，验收以删除越界依赖和保持行为为准。

<a id="boundaries"></a>
## 2. 目标结构与文件增减

只列关键路径。`app.py` 已经提供共享应用入口，继续直接实现新建、追问、恢复、审批接续和委派接入。减少它承担的规则和执行细节，避免再增加一层同名转发。

```text
src/
├── agent_ai/                     模型协议、流式解析和计量适配
├── agent_core/                   通用循环、运行状态、工具批次和事件
└── coding_agent/
    ├── cli/                      终端、Chat、RPC 的输入输出
    ├── sdk.py                    Python 会话句柄
    ├── app.py                    用户操作、持锁协调、连接各模块
    ├── config.py                 配置来源和有效值
    ├── features/subagent/
    │   ├── __init__.py           公开操作与结果
    │   ├── tasks.py              复用、证据、交付和排队规则
    │   └── service.py            运行、审批等待、超时和取消
    ├── harness/                  预设、能力表、单轮执行
    │   └── approved_tools.py     执行已经核准的 Bash 或 MCP 调用
    ├── core/                     文件、上下文、会话等共享能力
    │   ├── approval.py           审批请求与绑定校验
    │   ├── session.py            会话操作、锁和存储读写
    │   └── session_log.py        记录编解码、转换校验和回放
    ├── builtin/                  内置贡献、声明和启用条件
    ├── tools/                    独立工具实现
    ├── plugin_runtime/           插件发现、实例、钩子与作用域
    └── prompts/                  提示组装与预览
```

### 2.1 文件取舍

| 变动 | 具体处理 | 理由 |
| --- | --- | --- |
| 合并 2 个文件 | [Skills](../../src/coding_agent/plugins/skills/plugin.py) 和[模板](../../src/coding_agent/plugins/templates/plugin.py)的注册函数并入已有的 [`builtin/contributions.py`](../../src/coding_agent/host/contributions.py)，删除两个仅含注册转发的子包 | 两者都只调用 `ctx.resources.register(scan)`。各自保留插件 ID、授权、扫描器和禁用结果 |
| 合并 1 个文件 | [`supervisor.py`](../../src/coding_agent/plugins/subagent/supervisor.py) 并入 [`service.py`](../../src/coding_agent/plugins/subagent/service.py)，保留包级导出 | 审批等待、超时和取消属于同一次子任务，只有一个监督流程调用方 |
| 独立 1 个文件 | 从 `app.decide_approval` 提取 `harness/approved_tools.py` | 把调用前复核、单次执行、结果确认和资源清理放在一起。它不启动下一轮，也不导入 `app` |
| 独立 1 个文件 | 从 `core/session.py` 提取 `core/session_log.py` | 磁盘和内存共用同一套日志规则，可直接用字节样本验证旧会话。它不持锁、不读写文件、不加载插件 |

按现有源码估算，全部落地后 `src/` 的 Python 模块由 158 个变为 157 个，减少两个子目录。该数字仅说明文件去向。`builtin/registry.py`、`policy.py` 和 `contributions.py` 继续分开，保证静态发现不会加载工具实现。已有公开兼容入口保留，内部代码直接使用实际实现。

### 2.2 依赖和修改边界

| 要改的行为 | 主要修改位置 | 禁止连带的职责 |
| --- | --- | --- |
| 新增展示或输入方式 | `cli/`、`sdk.py` | 不解释委派日志、不写状态、不直接执行受控工具。评测也复用 `app` |
| 改某项用户操作的时序 | `app.py` | 不编写各功能的资格规则，不解析日志版本，不实现工具。下层不反向导入它 |
| 改跨轮业务规则 | `features/<功能>/` 的公开入口及内部实现 | 不互相导入，不获取可写存储、完整配置或任意执行权。单个工具和简单命令不建功能包 |
| 加工具或调整提示 | `tools/` 做执行，`builtin/` 做注册，`prompts/` 消费已授权贡献 | 工具不依赖插件宿主或具体功能模块。提示与注册都不能提权 |
| 改运行权限或插件生命周期 | `harness/` 组合策略，`plugin_runtime/` 执行通用检查和清理 | 不判断业务复用资格，插件不得自授例外。动态检查仍须在实际执行前复核 |
| 改历史格式或共享能力 | `core/` 内对应模块 | 回放不访问当前插件配置，不调用模型。`agent_core`、`agent_ai` 不依赖编程应用 |

**新增文件的条件**　先删除重复逻辑，再尝试放入现有责任模块。只有能指出独立变化的职责、要消除的依赖及可独立验证的行为，才拆出新文件。内部函数直接调用，只有跨权限、资源生命周期或依赖方向的操作才传回调。不为单个实现加接口、工厂或转发层。

<a id="flows"></a>
## 3. 用四条调用链规定边界

### 3.1 内置命令 · 先拆最小的一组操作

以 `/plan on` 为例。Chat 传入命令、参数和当前会话标识。`app.py` 调用 `builtin.commands.dispatch` 核对归属和启用条件，得到“请求开启规划模式”。`app.py` 调用现有配置与预设模块，核对宿主强制项和预设必需项，经存储操作在锁内检查暂停或未决状态并写入。成功后才返回新配置、提示和可选草稿。没有会话时只影响待创建会话的配置，写入失败时界面继续使用旧配置。

| 操作 | 内置贡献提供 | 宿主负责 | 必须保持 |
| --- | --- | --- | --- |
| `/plan` | 查询或开关意图、提示段 | 校验宿主限制，调用 `set_plan_mode` | 不重复取锁，不能关闭宿主强制规划，分叉按历史恢复 |
| `/review` | 目标和审查草稿 | 校验会话能否切换，应用只读预设 | 草稿需用户发送，已绑定的其他预设不被覆盖 |
| `/todo` | 任务展示和任务工具 | 在目标会话上下文中读取插件存储 | 临时会话不落磁盘，不能读取另一会话的数据 |
| `/usage` | 针对已提供记录汇总 | 只读取该会话的计量记录 | 未报告的用量仍为未知 |

以 `builtin.registry.PLUGIN_COMMANDS` 为命令归属的唯一清单。解析结果只允许宿主已支持的操作，每个操作核对原始内置来源。外部扩展的同名命令、字符串或返回对象不能触发特权操作。保留外部扩展协议，迁移内部 `dispatch` 的调用方和测试，不依靠通用的 `getattr(store, action)` 分发。

### 3.2 打开、追问与恢复 · 分清查看和执行

`app.py` 将 Chat 的 `check_open` 与现有 `submit_turn`、`resume_task` 共用的判断集中在一个函数里，按快照分别说明哪些操作可用及限制原因。`run_task`、`submit_turn` 和 `resume_task` 直接保留各自的写入流程。界面提示只对读取时刻有效，执行时重新持锁读状态，按目标工作区、预设、当前授权、会话限制和委派上限重新绑定。模型或端点不再可用时，保留打开历史、修正选择和确认历史传输的路径。

| 请求 | 应用判断 | 拒绝或中断时 |
| --- | --- | --- |
| 新建、普通追问 | 复用输入展开和能力预检。普通新轮从 `done` 开始，草稿、导航和 `steer` 分别走原转换 | 预检失败不消费输入。写入途中取消先等写完，再核对是否已保存 |
| 继续原轮 | 恢复完整历史、轮次起点和累计计数。上下文恢复仅接受对应溢出状态 | `requires_approval`、`no_progress`、`interrupted_tools` 禁止自动恢复。可展示待批请求，不进入模型循环 |
| 查看中断委派 | 返回可核对的委派与历史，补交另走专用操作 | 查看不能清除未决记录，也不意味着可追问 |
| `!` 与 `!!` | 应用执行本地快捷命令，宿主统一检查工作区、命令、插件和结果策略 | 需审批或被拒绝时零执行。`!!` 只在本地显示，`!` 仅把允许的结果加入待发送内容 |

各入口保留自己的生命周期。[SDK](../../src/coding_agent/sdk.py) 需要在新会话保存成功后就记住 ID，保留现有获取 ID 的方式。[RPC](../../src/coding_agent/plugins/entry/rpc/rpc.py) 仍以 `run_start` 切换连接绑定，预检失败保留原会话。评测继续调用同一应用入口，工程副本、判定和超时留在 [evals](../../evals/runner.py)。这些差异无需新增公开事件。

### 3.3 委派 · 功能给出判断，应用提交结果

`service.py` 统一管理审批等待和超时取消。`tasks.py` 集中处理关联匹配、复用、交付和排队，把 Chat 和 `_delegate_task` 中重复的判断移到这里。先缩小跨模块的输入与返回值。`start` 和 `decide_approval` 回调只返回子任务是否完成、停止原因和必要的结果文本。宿主保留可写的子状态以及持锁取得的证据。

| 责任 | 输入 | 输出和限制 |
| --- | --- | --- |
| `app.py` 读取事实 | 已锁定的父会话、目标子会话、当前授权 | 提取父子 ID、父步数、调用 ID、子轮次、任务、绑定字段、待处理批次和完成证据。锁顺序固定为父先子后，已有父锁的工具路径不重入 |
| `features/subagent` 判断 | 只读事实与用户意图 | 允许新建、继续指定轮次、补交、已交付或拒绝及原因。判定复用、证据范围和排队消息的目标轮次。没有写入权限 |
| `harness/delegation.py` 校验上限，`app.py` 发起子轮 | 业务判断和当前权限 | 重新核验工作区、端点、预算、工具来源和撤权。决定是否执行，用同一 `run_turn` 运行子会话。父轮通过参数接收委派回调，子轮运行同一执行函数但不绑定该回调，不加载项目或用户扩展 |
| `app.py` 持父锁提交 | 已过滤结果及原调用绑定 | `tasks.py` 返回交付判断和内容，`core/delegation_log.py` 负责配对、计数及下一状态的纯转换，由 `app.py` 调用 `store.append_step`。功能不直接修改 `AgentState` |

**三条路径必须区分。**

1. **模型委派**沿用父循环已经写入的工具批次。未指定目标时新建。指定子会话无法复用时返回拒绝原因，禁止回退到新建。正常工具结果由循环统一回填。
2. **手动发送**先按本次原始要求预检，在父日志中用一条 `direct_delegation` 记录同时建立输入、未决调用和关联，再写子轮绑定。成功交付后父会话完成，父模型不改写任务。父子日志分开写，任一侧不完整都不能拿上轮答案顶替。
3. **显式补交**仅接受可唯一核对的单个委派调用。持子锁取本轮证据，检查关联、任务和完成状态，重新过滤并复核撤权，再提交父结果。已交付时不重复追加，混合批次或证据不明时保持未决。整个补交过程不调用模型或重执行工具。

活动控制由当前聊天拥有，`features/subagent` 管理停止、调整和等待，替代按存储对象索引的模块级 `_active`。`follow` 只在内存排队，出队时再核对父会话、子轮次和可复用性。取消或超时等待同一次清理，在途写入结束后释放锁。历史查询、即时显示和补交共用字段过滤规则，已隐藏的正文不得通过重开、查询或复用重新出现。范围仍遵循[单层顺序委派](subagent.md#reuse)。

### 3.4 审批与工具执行 · 分开声明、绑定和执行

- **声明。** `builtin` 登记来源和能力，`harness` 根据可信来源、当前身份与配置形成有效工具表。将只读名单、保留名称、子级限制、图片返回和浏览器清理例外集中在宿主策略中。来源与动作都匹配才可使用例外，插件不能自行声明豁免。
- **绑定。** 输入预检、提示、模型声明和执行使用同一轮能力。预览不给执行权，持锁后只绑定一次。`ToolScope` 每次执行仍复查来源、工作区、授权和预算。失效回调不能扩大权限。退出先关闭执行权，随后清理本轮资源，借入实例由原宿主释放。
- **工具结果。** 通用循环保留配对和受保护暂停语义。将 [`append_tool_result`](../../src/agent_core/loop.py) 中的审批契约字段处理收敛为宿主提供的结果转换，只接受现有白名单。不能把 `ToolResult.meta` 整体写进历史或发送给模型。
- **普通批次。** `agent_core.loop` 决定何时调用 `before_tools` 和 `on_checkpoint`，`harness/runner.py` 同时提供两个回调。执行前记录成功后才开始工具。并行结果可乱序完成，按原请求顺序配对写入。`tool_end` 通知不能代替完整快照。
- **审批接续。** `core/approval.py` 统一解释契约版本、绑定及可选决定，终端只收集真实选择。`app.decide_approval` 持锁重新读取请求。批准路径由 `harness/approved_tools.py` 核验 Bash 上下文或重新发现 MCP，先经存储写入批准决定，再执行一次，结果过滤并确认保存后返回 `app.py` 继续原轮。用户拒绝时，记录拒绝决定并继续原轮，待批工具不执行。用户取消时，保留暂停且不请求模型。详情和取消保留轻量配置入口。
- **等待用户。** 读取审批详情后释放待批会话锁，实际决定到达时重新取锁并核对标识。子任务等待审批时，父轮仍持父锁，子锁按上述规则释放和重取。过期选择失效，重新展示后再收集决定，父级取消后到达的选择不可消费。
- **异常。** 执行前记录失败时零执行。可能已有副作用但结果未确认时保留未决，禁止自动重试、再次批准或通过恢复重放。MCP 启动许可与业务审批独立，普通预览不启动服务。详见[审批](../spec/approval.md)、[MCP](../spec/mcp.md)与[运行事件](../spec/runtime-events.md)。

拆分保持既有权限语义。默认 Bash 仍不提供文件系统沙箱。[缺陷记录](../fix/README.md)中的 FIX-164 委派时机和 FIX-165 跨工具写入范围分别属于任务行为与宿主执行策略，需要独立验收。

<a id="state"></a>
## 4. 状态所有权和兼容边界

| 状态 | 谁能改变 | 其他模块如何使用 |
| --- | --- | --- |
| 当前请求、活动工具批次、步数和停止原因 | 运行时在循环内推进。循环外仅由应用通过受校验的追问、审批或交付转换提交 | UI 订阅事件副本，功能拿只读事实。运行结束仍以保存结果为准 |
| 发送视图、摘要进度和用量 | `core/context.py` 计算，`harness/runner.py` 在检查点合并 | 变换、裁剪和摘要不覆盖完整消息。主请求和摘要分开计数，重开不重复入账 |
| 会话记录、未决批次、历史绑定 | `SessionStore` 统一校验、写入与回放，磁盘和内存使用相同规则 | 业务判断回答“现在是否允许”，回放校验回答“原记录是否自洽”。回放不执行插件、启动模型或追溯授予权限 |
| 有效权限、预设和模型 | 宿主基于配置与会话绑定判断并重验 | 历史记录只提供约束和选择。跨端点历史传输继续要求确认。协议编码与兼容性预检交给对应 `agent_ai` 适配器 |
| 扩展、插件存储和临时资源 | 工作区宿主管重载，实例管自己的贡献，单轮作用域管本轮执行权与借用关系 | 持有会话锁不自动获得插件权限。会话内使用插件存储时先取锁再绑定，退出先撤销绑定再解锁。内存会话沿用隔离的内存存储 |

### 4.1 先固定格式，再缩小存储模块

1. 保留 `SessionStore` 调用面。`session_log.py` 接收记录及前一状态，返回校验后的快照。`session.py` 负责读取、写入和查询，依赖方向固定为 `session → session_log`。新写入与重放复用同一份校验。历史、导出和诊断从已校验的快照生成只读结果，不能借查询补写记录。
2. 分别固定 v1 完整快照、v2 增量记录及旧字段缺省规则。审批绑定单独保留原字段集合和序列化方式，包括 Bash 与 MCP 的不同处理。用旧样本对比恢复状态、待批标识和损坏记录拒绝结果，再移除 `fields(AgentState)` 与全对象 `asdict` 的隐式依赖。
3. 在现有 `harness/runtime.py` 组合需要插件存储的会话作用域，区分“调用者已持锁”和“操作内部取锁”。例如 `append_step` 需要前者，`set_plan_mode` 属于后者。先清点直接使用 `claim` 获取插件存储的调用方和兼容测试，再切换实现。旧入口如需保留，用单向适配转发，禁止底层绕回兼容入口。
4. 保留 [SDK](../spec/sdk.md)、[会话日志与事件](../spec/runtime-events.md)、[上下文](../spec/context.md)、[工具](../spec/tools.md)和[现行插件接入约定](architecture.md#接入约定)中已生效的约定。涉及格式升级、切换默认权限或新增子 Agent 入口时，单独定义需求与兼容方案。

### 4.2 直接消除三组循环，不加目录

| 现有循环 | 改变哪条依赖 | 复验重点 |
| --- | --- | --- |
| `cli.render`、`transcript`、`edit_diff` | 工具预览与 Bash 输出格式化并入 `transcript.py`，使用展示端的排版参数。`edit_diff.py` 直接使用 `core.export.safe_text`。两者均不再导入 `render` | 终端控制字符、宽度、截断和展开 |
| `core.file_references`、`safety`、`skill_message` | `without_workspace_files` 和包裹标记归入已有的 `skill_message.py`。文件引用使用该格式，消息解析不再依赖文件读取 | 只从用户原始输入识别项目写入限制 |
| `core.skills`、`skill_settings` | `SkillDiagnostic` 随 `SkillSettings` 定义在 `skill_settings.py`，`skills.py` 直接导入并保留原名称 | 原导入、诊断内容、信任与扫描规则 |

**插件协调保留原位置。** `core/extensions.py` 继续管理工作区的多来源重载，公开来源、工具归属和有效性查询。预设、提示、权限模块不再遍历私有实例。`builtin/contributions.py` 负责注册资源，`core/skills.py` 和 `core/prompt_templates.py` 保留扫描和校验。静态发现与实例执行隔离，安全审计的历史来源分类独立于当前开关。

<a id="migration"></a>
## 5. 迁移顺序与验收

按依赖关系排序，各步可独立交付。先限制新耦合，再逐步删除旧依赖。每次只切换一个明确的调用入口，不同时修改业务规则、日志格式和目录结构。

| 顺序 | 从哪里开始 | 进入下一步前要看到的证据 |
| --- | --- | --- |
| 0　固定对照 | 在[架构测试](../../tests/architecture/test_dependencies.py)记录现有循环与已知反向依赖，用脱敏样本固定旧快照、审批绑定与委派交付 | 新增反向边或扩大任一循环会失败。旧记录可回放，损坏、重复、残缺记录的处理与迁移前一致 |
| 1　内置命令 | 合并两处[资源注册](../../tests/coding_agent/builtin/test_resources.py)。迁移 `/review`，删除 `builtin → harness`，再迁 `/plan`、`/todo`、`/usage` | [注册分发](../../tests/coding_agent/test_plugin_commands.py)、[规划和任务](../../tests/coding_agent/builtin/test_plan_todo.py)、[只读审查](../../tests/coding_agent/builtin/test_review_memory.py)均保持。新增断言验证处理函数拿不到存储写权限，命令禁用后不能调用 |
| 2　会话与入口 | 集中打开、恢复、追问的共用判断，迁移工作区绑定和快捷命令。保留 SDK、RPC 现有生命周期 | [恢复](../../tests/coding_agent/test_resume_app.py)、[本地命令](../../tests/coding_agent/test_input_shortcuts.py)、[SDK](../../tests/coding_agent/test_sdk.py)、[RPC](../../tests/coding_agent/test_rpc.py)覆盖查看与执行差异、失败后绑定及取消。Chat 不再解析委派日志或直接调 Bash |
| 3　委派 | 先分开交付判断与持锁提交，再合并 `supervisor.py` 和 `service.py`，收回排队规则 | [委派测试](../../tests/coding_agent/features/subagent/)覆盖两种存储、原轮取证、撤权、迟到决定、写入中断、重复补交。新增纯业务测试无需构造存储、工具和终端 |
| 4　审批与轮次权限 | 统一审批资格，将批准后的执行移入 `harness/approved_tools.py`，再集中工具例外策略 | [审批](../../tests/coding_agent/test_approval.py)、[MCP](../../tests/coding_agent/test_mcp.py)、[轮次绑定](../../tests/coding_agent/harness/test_execution.py)、[插件权限](../../tests/coding_agent/plugin_runtime/test_permissions.py)验证拒绝后待批工具零执行且原轮接续、取消保留暂停、批准单次消费、失效回调不可用。相同配置下工具顺序、来源、提示和限制一致 |
| 5　会话存储 | 在调用方收敛后提取 `session_log.py`，再把插件存储上下文移出底层锁 | [快照](../../tests/coding_agent/test_session_snapshots.py)、[恢复](../../tests/coding_agent/test_session_recovery.py)、[插件存储](../../tests/coding_agent/plugin_runtime/test_storage.py)和[摘要](../../tests/coding_agent/test_summary_batches.py)验证旧数据、累计用量、在途写入及权限撤销。底层存储不导入插件运行时 |

三组循环在固定对照后分别消除，每消除一组就删去相应测试例外。实施时逐项检查以下场景，验收范围仅指业务规则或显示文案变化，不包含相应测试和文档。

| 维护场景 | 应当修改 | 不应修改 |
| --- | --- | --- |
| 修改子会话复用资格 | `features/subagent/tasks.py` | Chat、工具、权限绑定和日志 |
| 调整委派超时后的清理顺序 | `features/subagent/service.py` | 工具注册、日志格式和终端 |
| 修改内置工具给模型的使用指导 | 对应 `builtin` 贡献 | 工具执行、应用入口、模型循环 |
| 修正旧日志默认字段的回放 | `core/session_log.py` | CLI、磁盘或内存存储实现 |

若简单变化仍需在多个模块重复改同一条判断，或者新增文件只负责转发参数，该步不算完成。

### 边界如何检查

- **静态检查**沿用 Python 语法树解析相对导入和函数内导入。分开检查直接导入、跨层可达性与模块循环。为遗留直接边逐条登记来源、目标和删除步骤，不按整个包豁免。检查 `app.py` 不依赖 CLI、SDK 或评测，`features` 只从包入口供外部调用，`builtin` 不依赖 `harness`，存储底层不依赖插件。禁止通过兼容转发或函数内导入绕回上层。
- **运行检查**用只提供必要操作的对象调用功能，核对它拿不到写会话和任意执行能力。对真实存储注入写入失败、取消和锁冲突，验证日志顺序、调用次数、拒绝原因及资源释放。静态检查无法证明回调安全、动态插件行为或跨进程清理。
- **回退条件**包括权限扩大、提示或工具集合意外变化、审批标识漂移、重复计量、未决状态消失、隐藏内容重新可见。出现任一情况就停止迁移，撤回该步入口切换并保留失败样本。只对纯计算做新旧并行对照，禁止双写会话、双发模型请求或用旧路径重试有副作用的操作。
