# 独立功能插件与组合设计

**实现与验证 · HAR-R7～HAR-R15**　基线 `a909d2b`。目前可用的接口见[启动组合与服务接口](../spec/harness-services.md)。[安装目录](../../src/coding_agent/plugins/catalog.toml)由发行包维护。用户配置只能引用已安装的组合或服务。

[目录归属](#layout) · [清单](#manifest) · [注册与撤销](#mount) · [组合包](#bundles) · [兼容与回退](#compatibility) · [Todo 试点](plugin-todo-pilot.md) · [设计取舍 D38](decisions.md#d38) · [分步计划](../product/roadmap.md#plugin-migration)

**判断拆分是否成功，先看一次删除。** 在隔离副本中移除 Todo 目录及其装配引用，构建并安装 wheel。新会话仍能启动、读文件和追问。帮助、模型工具表、事件订阅和可调用入口中均找不到 Todo。再把插件装回去，不改宿主代码就能恢复待办功能。旧会话按原绑定判断能否继续。

第三阶段拟进一步精简 `coding_agent/` 顶层，见[最小宿主提案](minimal-host.md)。下文保留第二阶段的目录和职责说明。

## 1. 迁移解决的问题

[第一阶段](harness-refactor.md)已让宿主选择循环、模型适配器、存储、上下文与工具表。在该基线中开发一个功能仍需同时了解[内置清单](../../src/coding_agent/host/catalog.py)、[贡献注册](../../src/coding_agent/host/contributions.py)、[命令分发](../../src/coding_agent/host/commands.py)和[轮次过滤](../../src/coding_agent/host/lifecycle.py)。基线中仅移走 `builtin/todo/` 就可能使集中导入失败。

借鉴 [DeepSeek Harness 的插件组合](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/architecture.zh.md#cordis)，由配置决定挂载哪些插件，插件声明依赖并登记可撤销的贡献。Li-Agent 保留三包、原有 Python 运行时和同一条执行链。**目录自治的单位是功能，最终授权的单位仍是宿主操作。** 能读取本插件会话数据，不等于能取得整份会话存储或批准命令。

<a id="layout"></a>
## 2. 一个功能应该放在哪里

路径以 `src/` 为根，一个能力只由一处发布。

```text
agent_ai/                           协议、传输、流式事件、计量适配
agent_core/                         通用状态、循环、工具与事件类型
coding_agent/
├── __main__.py、sdk.py、app.py     兼容入口与公开用户操作
├── harness/、core/、builtin/       启动、身份、授权、会话提交和取消顺序
├── plugin_runtime/                 发现、描述、解析、注册、作用域与清理
├── plugins/
│   ├── todo/、plan/、review/、usage_monitor/
│   ├── coding/、skills/、templates/
│   ├── filesystem/、search/、shell/、mcp/、web_fetch/、web_search/、browser/
│   ├── memory/、knowledge/、subagent/、agents/
│   ├── model/                      每个协议的服务入口
│   ├── loop/、tools/               默认循环、串行循环、工具注册表
│   ├── context/                    预算策略与摘要
│   ├── session/                    磁盘和内存后端
│   └── entry/                      普通终端、全屏终端、RPC
├── bundles/                        随包发布的插件组合
└── profiles/                       随包发布的启动组合模板
```

SDK 仍提供可嵌入的会话句柄。历史导入 `core.tools`、`cli.rpc` 和 `cli.rpc_tcp` 按需解析同一实现。它们不重复登记工具或服务。

| 迁移前分布 | 收拢到插件 | 必须留给公共层 |
| --- | --- | --- |
| `builtin/`、`tools/`、`prompts/` | 同一功能的清单、工具定义、执行、提示、命令与默认值 | 能力校验、工具配对、提示顺序与总预算、资源释放 |
| `features/`、`core/` 中的业务规则 | 记忆提议与召回、知识切分与引用、角色选择、组员排队规则 | 工作区和会话身份、跨会话授权、锁、执行前记录、审批与累计计量 |
| `harness/children.py`、`groups.py`、`cli/` | 子任务交付规则、任务组操作、面向具体功能的命令解析与展示 | 父子权限交集、额度预留、执行状态与交付结果落盘、输入输出协议 |
| `builtin/providers.py` 与协议实现 | 服务描述、工厂、协议选择所需的适配代码 | `agent_ai` 的协议实现、`agent_core` 的通用循环、宿主的端点确认和受控请求 |
| `core/session*.py`、`core/security*.py` | 各后端实际读写、锁和事务的实现 | 共享日志格式与回放校验、何时允许写入、审批标识、未决副作用保护 |

业务实现可以放进插件目录，同时接受普通参数并单独测试。只有入口模块接触插件注册上下文。确有多个消费者的纯代码可以留在公共模块，不能因此让通用模块反向导入某个插件。跨插件调用只能依赖已声明的服务或事件。例如 Agents 申请单项委派服务，不直接导入 Subagent 的私有任务对象。观察事件不代替授权决策或持久化提交。

<a id="manifest"></a>
## 3. 静态清单与信任来源

**随发行包提供的官方插件**使用 `plugin.toml`。发现阶段读取数据，不执行插件模块。下面展示 Todo 的实际清单，版本取自基线。`entry` 仅表示包内固定的注册入口，不能传入脚本路径或任意模块。

```toml
id = "builtin.todo"
version = "0.1.0b1"
api_version = 1
entry = "plugin.py:register"
capabilities = ["tools", "commands", "storage"]
tools = ["todo"]
commands = ["/todo"]
requires = []
optional = []
provides = []
explicit = true
session_key = "tasks"
restricted = ["child", "workspace"]
[help]
"/todo" = "查看当前会话待办"
```

- `id` 与 `version` 标识实现，`api_version` 对应[插件注册协议](../../src/coding_agent/plugin_runtime/types.py)。来源由宿主按安装边界赋值。目录名、清单自报和文件内容均不能把项目插件提升为官方插件。沿用现有版本和兼容策略，不能因文件搬家改写会话绑定。
- `capabilities` 是申请的能力。`tools` 和 `commands` 预告静态名称，注册结果须与清单及本轮允许的子集一致。MCP 的动态名称只能由已授权的宿主发现流程发布，保留名称前缀，不为展示帮助启动外部进程。
- `requires`、`optional`、`provides` 是服务依赖和输出，写法为 `服务名@接口主版本`。例如 `context.policy@1` 在解析时拆成名字和版本，对接已有 [Service](../../src/coding_agent/plugin_runtime/profile.py)。Todo 仅申请本插件的会话任务读写操作，不依赖整个存储服务。普通业务插件不能通过声明接管核心服务。
- 现有用户和项目的 `plugin.json` 加 `plugin.py`、单文件旁的 JSON 描述、历史扩展和已安装包各自保留解析与授权规则。[现有发现器](../../src/coding_agent/plugin_runtime/discovery.py)和新官方清单适配器输出同一类候选描述。统一冲突检查与生命周期，保留各来源的信任边界。现有 `PluginContext` 不要求新增接口。

**发现与启用分开。** 目录只决定哪些实现可供选择。省略 bundles 时使用历史顺序与原有默认开关。指定组合包则按展开顺序提供候选。单纯增加目录不能激活工具。旧名称和归属保留在只读兼容数据中，和可执行注册表分开。插件移除后还能解释旧审计记录，第三方也不能接管保留名。兼容数据不包含可调用入口，不能靠它重新启用插件。

**安装边界。** 只扫描受信安装根及约定的插件子目录。限制清单体积、层级和字段，拒绝越界、重定向、重复 ID 和冒用保留来源。验证入口、清单和资源在装配前后仍属原来源。按[当前打包配置](../../pyproject.toml)，`namespaces = false`，各级 Python 包都要有无副作用的 `__init__.py`。显式打包 TOML 与提示资源。逐批在源码路径之外用干净环境安装 wheel，清除 `PYTHONPATH` 后复核。额外检查 [PDF 工作进程](../../src/coding_agent/plugins/web_fetch/fetch.py)、[隔离工作进程](../../src/coding_agent/host/isolated.py)和 [Bash 启动路径](../../src/coding_agent/host/shell/local_bash.py)，文件移位可能使相对定位失效。

<a id="mount"></a>
## 4. 注册、停用与卸载

| 顺序 | 宿主动作 | 失败或取消 |
| --- | --- | --- |
| 1. 发现 | 读取描述，确定来源与静态名称，按操作选择根依赖。离线历史只需要可读后端与展示 | 非必需的异常候选隔离并诊断。显式要求的实现不可用则拒绝该操作 |
| 2. 解析 | 检查配置、权限、依赖版本、作用域、重名、环及唯一提供者。按依赖顺序构建计划 | 先报告消费者、依赖路径与失败原因，相关模型、工具和外部进程零启动 |
| 3. 注册 | 仅导入已选且获准的入口。每个贡献记录来源、作用域和撤销动作，统一写入未发布的候选表 | 拒绝越权或冲突注册。撤销已经登记的贡献，调用方看不到半份工具表 |
| 4. 激活 | 依次获取资源，一次发布完整能力快照。预览只用受控声明，不取得执行权 | 先使候选入口失效，再逆序关闭已取得的资源。清理失败需记录，继续清理其余资源 |
| 5. 执行 | 预检、模型声明和分发共用本轮快照。每次执行复核授权、来源、请求批次和会话 | 撤权立即阻止新调用。已开始的副作用按原日志结算，无法确认则保留未决记录 |
| 6. 卸载 | 空闲时切换组合，停止新调用，等待或取消在途任务，解绑命令、提示、工具、事件与服务，逆序释放 | 旧回调不可复用。替换失败时仅可沿用同根、仍获授权且依赖完整的旧实例 |

服务图决定创建顺序，插件的挂载关系决定谁负责回收。应用级工厂不能捕获会话锁和轮次回调。插件卸载不清空用户数据，不自动重新执行被中断的请求。配置文件实时监听不属于首批目标。空闲重载与进程重启分别验证。

### 各批迁移最容易遗漏的边界

| 批次 | 需要保留的行为 | 现有对照 |
| --- | --- | --- |
| R10 · 外部资源 | Web Fetch、Web Search、Browser 继续使用三个 ID，逐个停用。MCP 审批接续重新核对原来源、参数和权限，撤权只允许必要清理 | [审批接续](../../src/coding_agent/host/runtime.py) · [MCP](../../tests/coding_agent/test_mcp.py) |
| R11 · 数据与委派 | 主请求在实际发送前复核记忆。知识问答不带会话历史或工具，流返回后再核对授权。禁用任务组后允许查看和停止已有任务，禁止新建空父会话和补交 | [知识问答](../../tests/coding_agent/features/knowledge/test_commands.py) · [任务恢复](../../tests/coding_agent/features/agents/test_recovery.py) |
| R12 · 必需服务 | [服务解析](../../src/coding_agent/host/services.py)保留按操作取依赖的能力。换模型前验证目标历史与端点。临时会话不回退到磁盘，调用方提供的句柄保持原所有权 | [组合与替换](../../tests/coding_agent/harness/test_profiles.py) |
| R13 · 资源和预设 | 消除技能和模板对旧集中注册的反向依赖。未指定启用名单必须保持原语义，不能展开为全部插件显式启用，否则可能改变 Todo 和 Memory 的默认状态 | [资源贡献](../../tests/coding_agent/builtin/test_resources.py) · [预设](../../tests/coding_agent/harness/test_presets.py) |
| R14 · 前端 | 保留 `li-agent` 和 `python -m coding_agent` 引导点。把[前端集中导入](../../src/coding_agent/host/main.py)改为按需加载。移走任一可选前端，其他入口、帮助和离线历史仍可用 | [SDK](../../tests/coding_agent/test_sdk.py) · [RPC](../../tests/coding_agent/test_rpc.py) |

<a id="bundles"></a>
## 5. Bundle、Profile 和会话预设

**Bundle** 是可复用的插件列表，**Profile** 选择本次进程装载的组合与服务，**Preset** 在新建或重开会话时限制可用能力。用户的授权和工作区策略始终生效。插件进入组合不会自动获得网络、命令、记忆、委派或工作区写权限。

随包的 [reader 组合](../../src/coding_agent/bundles/reader.toml) 只引入文件插件。示例只列业务插件，`base` 单独提供运行所需的核心服务。

```toml
plugins = ["builtin.filesystem"]
```

再在启动组合中引用它。[read_profile](../../src/coding_agent/plugin_runtime/profile.py) 支持以下写法。省略 `bundles` 时无需改写旧配置。

```toml
[profile.reader]
bundles = ["base", "reader"]
entry = "builtin.entry.chat"
loop = "builtin.loop.serial"
session_store = "builtin.session.memory"
preset = "minimal"
```

1. 兼容旧配置。省略 `bundles` 时维持原装配顺序、默认开关及服务绑定。组合包可通过 `includes` 列出先行组合，按声明顺序先展开引用再处理本地 `plugins`。同一 ID、来源和版本重复引用只挂载一次，保留全部引用来源，最后一个持有方释放时才卸载。不同来源冲突、未知引用、循环引用和无法确定的单选服务要报告完整路径。
2. 组合只提供候选。显式服务选择须指向可用且受信的提供者。显式禁用优先于启用，必需依赖被禁用时拒绝消费方。预设、允许列表和业务授权取交集。例如 `reader` 可选文件工具，`minimal` 最终只允许 `read`。父会话、子角色和受限工作区的上限不能被组合扩大。
3. 同一份有效配置应能解释每个插件由哪个组合引入、为什么未启用、哪个来源提供了服务。诊断仅输出脱敏标识与原因。CLI、SDK 和 RPC 对相同组合形成相同能力快照，分别保留当前会话 ID 绑定时机与终端交互限制。
4. 官方前端最终也使用这条路径。显式 CLI 子命令优先。不得因用户默认组合、项目文件或缺失前端自动打开监听端口。只读历史不能为显示插件信息而激活业务代码。

<a id="compatibility"></a>
## 6. 兼容、验证和回退

**一次只切换一个来源。** R8 先让旧内置描述和新目录通过同一候选接口。R9 切换 Todo 时同时撤去旧的集中注册。迁移一个插件，先比较静态声明与提示，再切换运行路径。禁止新旧两套执行器双写会话，禁止用重复 API 调用掩盖结果差异。

- **历史可用性。** 固定[预设摘要](../../src/coding_agent/host/preset_binding.py)涉及的旧插件 ID、版本与顺序。`BUILTINS` 按原顺序参与计算，不能把 `PROJECT_PLUGINS` 直接追加到旧摘要。核心提供者和自定义宿主绑定按原语义处理。布局变化不能改变摘要。组合确实改变执行语义时拒绝不兼容的续跑，保留只读历史。若旧格式无法表达差异，先交付版本化兼容方案。
- **故障与回退。** 对同一组脱敏日志做旧版读写、新版读写、旧版重开。若出现权限扩大、遗失未决请求、审批绑定变化或重复计量，停止迁移该插件。停新请求、释放持有资源，在独立副本恢复上一版匹配的代码和组合。同一日志只由一个版本持锁写入。`requires_approval`、`no_progress`、`interrupted_tools` 不能靠切换版本解除。
- **架构检查。** 扩展[依赖测试](../../tests/architecture/test_dependencies.py)，同时检查旧路径和新插件包。宿主不能静态导入业务实现，插件不能导入其他插件的私有模块，发现阶段不能加载实现。迁走最后一个旧包时同步替换旧测试的存在性断言，保留依赖方向约束。对动态加载另做移除目录、伪造来源、清理计数和旧回调失效测试。
- **发布证据。** 对每步保存源码与 wheel 清单、默认配置差异、失败与回退结果。真实任务使用独立项目，分别记录请求数、工具调用、停止原因、最终文件、历史和用量。只把实际执行过的场景计入验收，沿用[第一阶段记录](../history/log-20270101-harness-refactor.md)的去重和未覆盖项口径。
