# Li-Agent 插件化架构与实施清单

**设计目标**　构建一个兼容主流 Agent 扩展生态、支持插件化组合的轻量级 Python Agent Harness。先让一套运行时通过配置构建 Coding、Minimal、Review 三种 Agent。外部生态适配另行规划。

**原六阶段方案。** 本页保留 HAR 与 BPL 原始编号、范围和验收依据。文中的目录、接口和命令属于原设计，当前支持范围见[项目架构](architecture.md)和[功能清单](../product/features.md)。后续服务替换与装配顺序见[重构设计](harness-refactor.md)和[迁移计划](../product/roadmap.md#harness-refactor)。

[目录与边界](#layout) · [运行流程](#flow) · [六阶段实施](#phases) · [内置插件](#builtin) · [功能清单](#requirements) · [验收](#acceptance)

<a id="layout"></a>
## 1. 目录与职责

保留三个 Python 包。模型适配和通用循环不依赖具体插件。应用层负责组装，宿主保留会话完整性、审批、预算、取消和工具结果配对的最终控制权。按实际职责拆文件，迁移时先切换注册路径，再移动实现，避免同时改变行为和导入路径。

```text
Li-Agent/
├── src/
│   ├── agent_ai/                   模型通信
│   │   ├── types.py                消息与响应
│   │   ├── openai_compatible.py     模型适配
│   │   ├── streaming.py            流式处理
│   │   ├── tokenization.py         Token 计算
│   │   └── retry.py                重试
│   ├── agent_core/                 通用执行机制
│   │   ├── loop.py                 主循环
│   │   ├── state.py                运行状态
│   │   ├── events.py               核心事件
│   │   ├── tools.py                Tool、ToolResult、ToolRegistry
│   │   └── policies.py             通用执行策略回调
│   └── coding_agent/
│       ├── __main__.py             程序入口
│       ├── app.py                  任务编排
│       ├── config.py               宿主配置
│       ├── sdk.py                  对外调用
│       ├── harness/                组合 Agent
│       │   ├── builder.py          AgentBuilder
│       │   ├── runtime.py          AgentRuntime
│       │   ├── capabilities.py     AgentCapabilities
│       │   ├── preset.py           AgentPreset
│       │   └── workspace.py        工作区绑定
│       ├── plugin_runtime/         运行插件
│       │   ├── api.py              公共注册接口
│       │   ├── types.py            描述对象与来源
│       │   ├── context.py          PluginContext
│       │   ├── manager.py          PluginManager
│       │   ├── registry.py         注册记录与归属
│       │   ├── discovery.py        查找候选
│       │   ├── loader.py           加载入口
│       │   ├── lifecycle.py        激活、重载与释放
│       │   ├── hooks.py            执行决策
│       │   ├── events.py           订阅核心事件
│       │   ├── services.py         服务提供与消费
│       │   ├── dependencies.py     依赖顺序
│       │   ├── permissions.py      插件授权
│       │   ├── storage.py          插件状态
│       │   ├── packages.py         本地包
│       │   └── diagnostics.py      插件诊断
│       ├── prompts/                组装系统提示词
│       │   ├── builder.py          收集模块
│       │   ├── section.py          模块定义
│       │   ├── registry.py         模块注册
│       │   ├── renderer.py         排序与渲染
│       │   ├── variables.py        受控变量
│       │   ├── runtime.py          动态环境
│       │   ├── instructions.py     项目规则
│       │   └── diagnostics.py      来源与用量
│       ├── core/                   宿主基础设施
│       │   ├── session.py          持久化与恢复
│       │   ├── context.py          上下文预算与压缩
│       │   ├── summary_input.py    摘要输入
│       │   ├── approval.py         审批
│       │   ├── safety.py           安全策略
│       │   ├── disk.py             磁盘操作
│       │   ├── metrics.py          运行指标
│       │   ├── convergence.py      任务收敛
│       │   ├── diagnostics.py      请求诊断
│       │   ├── images.py           图片输入
│       │   └── export.py           会话导出
│       ├── tools/                  独立工具实现与执行适配
│       ├── builtin/                官方内置插件，详见第 4 节
│       ├── presets/
│       │   ├── coding.toml
│       │   ├── minimal.toml
│       │   └── review.toml
│       └── cli/                    终端交互
│           ├── main.py
│           ├── chat.py
│           ├── editor.py
│           ├── render.py
│           ├── sidebar.py
│           ├── status.py
│           ├── plugin_view.py
│           ├── prompt_view.py
│           └── preset_view.py
├── examples/
│   ├── plugins/                    hello_world、custom_tool、custom_command、
│   │                               custom_prompt、tool_guard
│   └── presets/
├── tests/
│   ├── agent_ai/
│   ├── agent_core/
│   └── coding_agent/               harness、plugin_runtime、prompts、builtin、integration
├── evals/
├── scripts/
├── docs/                           product、design、spec、plugins、tasks、reports
├── pyproject.toml
├── uv.lock
├── README.md
└── LICENSE
```

### 用户与项目资源

| 路径 | 用户级 `~/.coding-agent/` | 项目级 `<项目>/.coding-agent/` |
|---|---|---|
| `settings.json` | 用户设置 | 项目设置 |
| `plugins/`、`packages/` | 自定义插件与已安装包 | 项目专属插件与包 |
| `presets/`、`skills/`、`prompts/` | 跨项目资源 | 当前项目资源 |
| `sessions/`、`storage/<插件 ID>/` | 会话与分插件存储 | 通过工作区标识区分作用域 |
| `cache/`、`logs/` | 可重建缓存与日志 | 不默认写入项目 |

全局规则位于 `~/.coding-agent/AGENTS.md`，项目规则沿用项目根及子目录的发现机制。发现项目插件时只读静态元数据，执行入口前校验授权。进程内 Python 插件只能加载受信代码，接口权限声明无法隔离任意 Python 代码。

<a id="flow"></a>
## 2. 一次任务如何运行

1. **启动**。AgentBuilder 绑定工作区，解析预设和配置。PluginManager 发现候选、校验来源与冲突，分批注册和激活。注册失败撤销该插件贡献，不能启用必需的限制时停止构建受限预设。
2. **准备轮次**。AgentRuntime 结合预设、宿主权限和插件限制，生成 AgentCapabilities。工具声明、可执行绑定和工具提示词使用同一组生效工具。子 Agent 独立绑定执行参数。
3. **构建请求**。插件贡献英文指令及工具摘要。宿主按来源、条件和稳定顺序渲染，保留原文项目规则与技能索引。动态环境独立维护，预算检查基于最终请求。
4. **执行**。Event 通知订阅者。Hook 可以返回决策，禁止放宽宿主限制。拒绝、异常、取消和审批暂停沿用工具配对及日志规则。若调用参数变化，重新校验权限和审批绑定。
5. **重载与恢复**。运行中保持当前快照，空闲时替换已成功激活的实例。旧实例仅在同工作区且仍获授权时可回退。恢复会话重新核对预设、插件版本、模式和授权，不重放未决副作用。
6. **退出**。清理订阅、工具、命令、提示词及服务。共享实例由所有者释放，临时检查不重复激活插件。

| 预设 | 示例组合 | 关键验证 |
|---|---|---|
| Coding | Coding、Filesystem、Shell、Search、Skills，可选 Todo、Subagent | 默认保留原有工具开关和审批行为 |
| Minimal | 精简身份与 Filesystem 的 read | 仅声明 read，不出现写入或 Shell 指引 |
| Review | Review、Filesystem 只读部分、Search、Skills | 只允许 read、grep、find、ls，检查间接写入和委派路径 |

预期入口为 `li-agent chat --preset coding`、`--preset minimal`、`--preset review`，SDK 使用同一组装逻辑。只读约束需要执行层验证，不能只靠系统提示词。

<a id="phases"></a>
## 3. 六阶段实施与迁移

| 阶段 | 关联范围 | 改造路径 | 退出条件 |
|---|---|---|---|
| 1 统一构建 | HAR-01 | 从 app.py 提取组装逻辑，将 _TurnTools 演进为 AgentCapabilities | run、chat、resume、压缩及分支检查共享能力解析，默认行为回归通过 |
| 2 插件运行时 | HAR-02～05、HAR-12 | 分拆 core/extensions.py，迁移 core/packages.py，保留旧注册入口 | 内置和受信外部插件共用注册接口，预设与 Hook 在阶段 4 接入，失败回滚与撤权可验证 |
| 3 工具与提示词 | HAR-06～07、BPL-01～06 | 由 builtin/registry.py 维护清单、harness/tool_registry.py 组装工具，拆分 core/prompt.py 的正文和构建机制 | Coding、Filesystem、Shell、Search、Skills、Templates 能独立贡献能力，英文提示词随启用工具变化 |
| 4 预设和行为控制 | HAR-08～09 | 接入 Hook、权限过滤、会话绑定和 CLI/SDK 预设选择 | 三种 Agent 共用循环，仅调整组合即可切换 |
| 5 开发体验 | HAR-10、13、14、BPL-12 | 接入配置、存储、UI、管理与诊断，编写开发示例 | 可从示例加载插件，查看来源、状态和失败原因 |
| 6 实际插件验证 | BPL-07～11、按需 HAR-11 | 用 Todo、Plan、Subagent、Review、Memory 验证接口，出现真实依赖再引入服务管理 | 用真实任务验证多步执行、权限及会话恢复 |

HAR 编号定义宿主与插件的接口，BPL 编号标识使用接口的内置插件。两者按同一交付验收。阶段 3 只分离委派工具的注册，阶段 6 验证子任务执行与恢复。阶段 4 先验证 Review 的只读配置，阶段 6 验证完整审查流程。各阶段未指定日期。

<a id="builtin"></a>
## 4. 内置插件目录与迁移清单

路径相对 `src/coding_agent/builtin/`。显式清单放在 `registry.py`，每个插件按需提供 `plugin.py` 和资源文件。表内花括号表示多个文件。工具实现统一放在同级的 `tools/` 下，插件入口负责组合、注入和注册。

| 编号 | 目录 | 目标文件和职责 | 迁移起点 | 优先级 |
|---|---|---|---|---|
| BPL-01 | coding/ | config.py、prompts/{identity,principles,task_execution,autonomy,coding_guidelines,verification,communication}.md | core/prompt.py 中的角色与行为指令 | P0 |
| BPL-02 | filesystem/ | 注册 read、read_image、edit、write，注入工作区和技能目录 | tools/filesystem/ | P0 |
| BPL-03 | shell/ | 注入 Shell 配置并注册 Bash | tools/shell/、core/shell/ | P0 |
| BPL-04 | search/ | 注册 grep、find、ls | tools/search/discovery.py | P0 |
| BPL-05 | skills/ | discovery.py、loader.py、settings.py、invocation.py、commands.py、resources.py、prompts/skills.md | core/skills.py 及相关模块 | P0 |
| BPL-06 | templates/ | loader.py、expander.py、commands.py | core/prompt_templates.py | P1 |
| BPL-07 | subagent/ | 注册 delegate_task，宿主保留会话控制 | tools/subagent/ | P1 |
| BPL-08 | todo/ | 注册 todo、注入会话存储并提供命令 | tools/todo/ | P1 |
| BPL-09 | plan/ | commands.py、policy.py、state.py、prompts/plan.md | 新增候选，规划与工具限制 | P1 |
| BPL-10 | review/ | commands.py、prompts/review.md | 新增候选，代码审查 | P1 |
| BPL-11 | memory/ | 注册 memory、复查授权并注入项目存储和提示 | tools/memory/ | P2 |
| BPL-12 | usage_monitor/ | 用量、耗时及模型统计展示 | 复用 core/metrics.py | P2 |

<a id="requirements"></a>
## 5. 功能清单

14 组共 168 个设计检查项，含已有能力复用、迁移及新增需求。HAR 和 BPL 是方案内编号，不计为新增产品项。优先级按原方案保留，接口名称供实施设计使用。

### HAR-01 Agent Harness 统一组装

| 编号 | 优先级 | 功能要求 |
|---|---|---|
| HAR-01-01 | P0 | AgentBuilder 统一构建入口 |
| HAR-01-02 | P0 | AgentRuntime 管理实例及生命周期 |
| HAR-01-03 | P0 | AgentCapabilities 描述生效能力 |
| HAR-01-04 | P0 | 绑定工作区和运行环境 |
| HAR-01-05 | P0 | 解析宿主、用户、项目和预设配置 |
| HAR-01-06 | P0 | 统一工具组装 |
| HAR-01-07 | P0 | 统一提示词组装 |
| HAR-01-08 | P0 | 统一扩展加载 |
| HAR-01-09 | P0 | 每轮生成稳定的能力快照 |
| HAR-01-10 | P0 | 统一释放资源 |
| HAR-01-11 | P0 | CLI、SDK、RPC 共用执行入口逻辑 |
| HAR-01-12 | P0 | 执行、恢复、压缩、分支检查共用能力解析 |

### HAR-02 插件基础协议

| 编号 | 优先级 | 功能要求 |
|---|---|---|
| HAR-02-01 | P0 | 统一插件描述对象 |
| HAR-02-02 | P0 | 唯一插件 ID |
| HAR-02-03 | P0 | 声明插件版本 |
| HAR-02-04 | P0 | 区分内置、用户、项目、安装包来源 |
| HAR-02-05 | P0 | 统一注册入口 |
| HAR-02-06 | P0 | 提供 PluginContext |
| HAR-02-07 | P0 | 描述对象声明配置键及所属插件，解析规则见 HAR-10 |
| HAR-02-08 | P0 | 声明插件 API 版本 |
| HAR-02-09 | P0 | 命名空间及保留名称 |
| HAR-02-10 | P0 | 作者、描述和能力声明 |

### HAR-03 插件发现与加载

| 编号 | 优先级 | 功能要求 |
|---|---|---|
| HAR-03-01 | P0 | 发现内置插件 |
| HAR-03-02 | P0 | 发现用户插件 |
| HAR-03-03 | P0 | 发现项目插件 |
| HAR-03-04 | P0 | 发现已安装本地包 |
| HAR-03-05 | P0 | 支持单文件 Python 入口 |
| HAR-03-06 | P0 | 支持目录型插件 |
| HAR-03-07 | P0 | 校验描述及入口 |
| HAR-03-08 | P0 | 导入代码前调用 HAR-12-01～02 的授权检查，拒绝时不执行入口 |
| HAR-03-09 | P0 | 发现阶段检测重复插件 ID，注册阶段的工具冲突见 HAR-06-10 |
| HAR-03-10 | P0 | 按预设与配置选择加载 |
| HAR-03-11 | P0 | 报告加载结果及失败原因 |
| HAR-03-12 | P0 | 保留现有项目扩展入口 |

### HAR-04 插件生命周期

| 编号 | 优先级 | 功能要求 |
|---|---|---|
| HAR-04-01 | P0 | 注册能力 |
| HAR-04-02 | P0 | 激活实例 |
| HAR-04-03 | P0 | 停用实例 |
| HAR-04-04 | P0 | 释放资源 |
| HAR-04-05 | P0 | 控制启用状态 |
| HAR-04-06 | P0 | 空闲时重载 |
| HAR-04-07 | P0 | 隔离加载与普通回调异常，安全决策失败按 HAR-12-12 处理 |
| HAR-04-08 | P0 | 注册失败时撤销该插件本次注册的全部贡献 |
| HAR-04-09 | P0 | 激活失败回滚 |
| HAR-04-10 | P0 | 内容未变时复用实例 |
| HAR-04-11 | P0 | 退出时按顺序清理 |
| HAR-04-12 | P0 | 取消期间释放资源 |

### HAR-05 统一插件注册 API

| 编号 | 优先级 | 功能要求 |
|---|---|---|
| HAR-05-01 | P0 | 工具注册 `ctx.tools.register()` |
| HAR-05-02 | P0 | 命令注册 `ctx.commands.register()` |
| HAR-05-03 | P0 | 提示词注册 `ctx.prompts.register()` |
| HAR-05-04 | P0 | 事件订阅 `ctx.events.on()` |
| HAR-05-05 | P0 | 决策回调 `ctx.hooks.register()` |
| HAR-05-06 | P0 | 激活回调 `ctx.lifecycle.on_activate()` |
| HAR-05-07 | P0 | 清理回调 `ctx.lifecycle.on_cleanup()` |
| HAR-05-08 | P0 | 上下文变换 `ctx.context.register_transform()` |
| HAR-05-09 | P0 | 读取配置 `ctx.config.get()` |
| HAR-05-10 | P0 | 插件日志 `ctx.logger` |
| HAR-05-11 | P0 | 能力查询 `ctx.capabilities` |
| HAR-05-12 | P0 | 资源访问 `ctx.resources` |

### HAR-06 内置工具插件化

| 编号 | 优先级 | 功能要求 |
|---|---|---|
| HAR-06-01 | P0 | 迁移 read、edit、write |
| HAR-06-02 | P0 | 迁移 Bash 执行能力 |
| HAR-06-03 | P0 | 迁移 grep、find、ls |
| HAR-06-04 | P0 | 分离 delegate_task 注册逻辑 |
| HAR-06-05 | P0 | 记录工具名称、描述、来源及能力 |
| HAR-06-06 | P0 | 注册用途摘要 |
| HAR-06-07 | P0 | 注册独立调用指导 |
| HAR-06-08 | P0 | 按配置过滤工具 |
| HAR-06-09 | P0 | 将 HAR-09-07 声明的允许列表应用到工具分发与模型声明 |
| HAR-06-10 | P0 | 处理同名工具冲突 |
| HAR-06-11 | P0 | 工具随插件激活和释放 |
| HAR-06-12 | P0 | 声明、权限及提示词保持一致 |

### HAR-07 系统提示词插件化

| 编号 | 优先级 | 功能要求 |
|---|---|---|
| HAR-07-01 | P0 | 统一提示词注册中心 |
| HAR-07-02 | P0 | 独立模块 |
| HAR-07-03 | P0 | 稳定排序 |
| HAR-07-04 | P0 | 插件贡献静态和动态指令 |
| HAR-07-05 | P0 | 按生效能力条件注入 |
| HAR-07-06 | P0 | 停用时移除关联指令 |
| HAR-07-07 | P0 | 默认英文编程角色及行为指令 |
| HAR-07-08 | P0 | 仅渲染已启用工具在 HAR-06-06～07 注册的摘要和指导 |
| HAR-07-09 | P0 | 独立管理动态环境 |
| HAR-07-10 | P0 | 注入项目规则 |
| HAR-07-11 | P0 | 输出模块来源及 Token 计量输入，供分项统计与诊断视图复用 |
| HAR-07-12 | P0 | 预览最终组装结果 |

### HAR-08 事件与 Hook

| 编号 | 优先级 | 功能要求 |
|---|---|---|
| HAR-08-01 | P1 | Event `session_start` |
| HAR-08-02 | P1 | Event `session_end` |
| HAR-08-03 | P0 | Hook `before_agent_start` |
| HAR-08-04 | P0 | Event `agent_start` |
| HAR-08-05 | P0 | Event `turn_start` |
| HAR-08-06 | P0 | Hook `before_model_request` |
| HAR-08-07 | P1 | Event `after_model_response` |
| HAR-08-08 | P0 | Hook `before_tool_call` |
| HAR-08-09 | P0 | Event `tool_start` |
| HAR-08-10 | P0 | Event `tool_end` |
| HAR-08-11 | P1 | Hook `after_tool_call` |
| HAR-08-12 | P0 | Event `turn_end` |
| HAR-08-13 | P1 | Hook `before_compaction` |
| HAR-08-14 | P1 | Event `after_compaction` |
| HAR-08-15 | P0 | Event `agent_end` |
| HAR-08-16 | P1 | Event `agent_error` |

复用核心事件。每个 Hook 需规定执行顺序、输入与返回值、异常、超时、取消、权限边界、多插件冲突处理和会话记录行为。

### HAR-09 Agent Preset

| 编号 | 优先级 | 功能要求 |
|---|---|---|
| HAR-09-01 | P0 | 预设数据结构 |
| HAR-09-02 | P0 | Coding 默认预设 |
| HAR-09-03 | P0 | Minimal 极简预设 |
| HAR-09-04 | P1 | Review 审查预设 |
| HAR-09-05 | P1 | TOML 解析 |
| HAR-09-06 | P0 | 插件启停配置 |
| HAR-09-07 | P0 | 预设声明允许的工具名，明确区分未配置与空列表 |
| HAR-09-08 | P1 | 角色配置 |
| HAR-09-09 | P1 | 模型配置 |
| HAR-09-10 | P1 | 权限策略配置 |
| HAR-09-11 | P1 | 用户预设 |
| HAR-09-12 | P1 | 项目预设 |
| HAR-09-13 | P1 | CLI 选择 |
| HAR-09-14 | P1 | SDK 选择 |
| HAR-09-15 | P0 | 会话绑定预设 |
| HAR-09-16 | P0 | 恢复时检测预设缺失、插件版本或组合变化，授权复核见 HAR-12-11 |

### HAR-10 插件配置与状态存储

| 编号 | 优先级 | 功能要求 |
|---|---|---|
| HAR-10-01 | P1 | 按插件 ID 解析配置，其他插件的同名键互不覆盖 |
| HAR-10-02 | P1 | 结构及类型校验 |
| HAR-10-03 | P1 | 默认配置 |
| HAR-10-04 | P1 | 用户级覆盖 |
| HAR-10-05 | P1 | 项目级覆盖 |
| HAR-10-06 | P1 | 预设配置 |
| HAR-10-07 | P1 | 全局存储 |
| HAR-10-08 | P1 | 项目存储 |
| HAR-10-09 | P1 | 会话存储 |
| HAR-10-10 | P1 | 轮次临时状态 |
| HAR-10-11 | P1 | 按插件命名空间隔离数据 |
| HAR-10-12 | P1 | 恢复会话时恢复插件状态 |

### HAR-11 插件服务与依赖管理

原清单记录通用依赖需求。后续按[服务契约草案](plugin-services.md#selection)先验证宿主选择的模型适配器与循环，服务查找限于已声明且获准的依赖。

| 编号 | 优先级 | 功能要求 |
|---|---|---|
| HAR-11-01 | P2 | 共享服务注册 |
| HAR-11-02 | P2 | 提供服务 |
| HAR-11-03 | P2 | 获取服务 |
| HAR-11-04 | P2 | 声明必需依赖 |
| HAR-11-05 | P2 | 声明可选依赖 |
| HAR-11-06 | P2 | 解析依赖与加载顺序 |
| HAR-11-07 | P2 | 检测循环依赖 |
| HAR-11-08 | P2 | 诊断缺失依赖 |
| HAR-11-09 | P2 | 停用并清理服务 |

### HAR-12 插件安全与权限

| 编号 | 优先级 | 功能要求 |
|---|---|---|
| HAR-12-01 | P0 | 检查插件信任 |
| HAR-12-02 | P0 | 校验项目授权 |
| HAR-12-03 | P0 | 校验插件申请的权限是否在已授权范围内 |
| HAR-12-04 | P0 | 宿主执行最终检查 |
| HAR-12-05 | P0 | 限制工具访问 |
| HAR-12-06 | P0 | 落实只读模式 |
| HAR-12-07 | P0 | 接入现有审批流程 |
| HAR-12-08 | P0 | 撤权后停止使用 |
| HAR-12-09 | P0 | 保护敏感数据 |
| HAR-12-10 | P0 | 记录插件来源和执行情况 |
| HAR-12-11 | P0 | 恢复时重新校验授权 |
| HAR-12-12 | P0 | 安全关键 Hook 失败时阻止意外放行 |

### HAR-13 插件 UI 与用户交互

| 编号 | 优先级 | 功能要求 |
|---|---|---|
| HAR-13-01 | P1 | 消息通知 `ctx.ui.notify()` |
| HAR-13-02 | P1 | 用户确认 `ctx.ui.confirm()` |
| HAR-13-03 | P1 | 单选 `ctx.ui.select()` |
| HAR-13-04 | P1 | 文本输入 `ctx.ui.input()` |
| HAR-13-05 | P1 | 状态栏 `ctx.ui.set_status()` |
| HAR-13-06 | P1 | 自定义组件 `ctx.ui.set_widget()` |
| HAR-13-07 | P1 | 工具展示 `ctx.ui.register_tool_renderer()` |
| HAR-13-08 | P1 | 快捷键 `ctx.ui.register_shortcut()` |
| HAR-13-09 | P1 | SDK、RPC 和非 TTY 环境提供降级行为 |

### HAR-14 插件管理与可观测性

| 编号 | 优先级 | 功能要求 |
|---|---|---|
| HAR-14-01 | P1 | 列出插件 `/plugins` |
| HAR-14-02 | P1 | 查看详情 `/plugins info` |
| HAR-14-03 | P1 | 启用 `/plugins enable` |
| HAR-14-04 | P1 | 停用 `/plugins disable` |
| HAR-14-05 | P1 | 命令 `/plugins reload` 复用 HAR-04-06 的空闲重载流程 |
| HAR-14-06 | P1 | 诊断 `/plugins doctor` |
| HAR-14-07 | P1 | 查看工具 `/tools` |
| HAR-14-08 | P1 | 命令 `/prompt sections` 展示 HAR-07 的模块与来源 |
| HAR-14-09 | P1 | 查看预设 `/presets` |
| HAR-14-10 | P1 | 查看生效能力 `/capabilities` |
| HAR-14-11 | P1 | 记录加载耗时 |
| HAR-14-12 | P1 | 记录插件错误 |

<a id="acceptance"></a>
## 6. 架构验收

| 场景 | 可观察结果 |
|---|---|
| 注册工具 | 无需改主循环或应用任务编排 |
| 注册命令 | 无需改 CLI 核心分发逻辑 |
| 注册提示词 | 无需改 Prompt Builder |
| 新增内置插件 | 仅通过统一插件协议和内置清单注册 |
| 新增受信外部插件 | 不修改 Li-Agent 源码即可加载 |
| 禁用 Shell | 模型工具列表、Schema 和提示词均无 Bash |
| 关闭文件写入 | read 保留，edit、write 不可调用 |
| Minimal | 仅加载声明能力，检查模型请求与实际分发 |
| Review | 拒绝直接与间接写入，在隔离测试副本核对文件未变化 |
| 加载失败 | 显示来源与原因，保留仍获授权的有效状态 |
| 重载 | 连续重载不重复注册，运行中的轮次不受影响 |
| 会话恢复 | 能识别插件缺失、版本变化及撤权，未决操作不会自动重放 |
| Agent 组合 | 三种预设切换无需改核心代码 |
| 复杂任务 | 使用真实模型完成多步骤任务，以独立结果检查验证 |
| 现有功能 | 对照迁移前基线跑回归与真实任务，单列原有失败、跳过和未覆盖项 |

## 7. 原方案的范围边界

当前范围保留本地受信扩展和已有 wheel 管理。暂缓 Pi TypeScript、Claude Code 和 Gemini CLI 插件兼容、MCP 客户端、Node.js 插件宿主、第三方市场、GitHub 与 PyPI 远程安装、独立插件 SDK 软件包发布、完整依赖注入框架、非受信任插件进程隔离及多 Agent 团队协作。已有单次子 Agent 委派仍按 BPL-07 迁移。
