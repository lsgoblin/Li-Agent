# 第三阶段重构 · 精简 coding_agent

**目标**　从 `d75862f` 的 16 个顶层条目收敛到 **5 个目录、2 个文件**。只调整应用层的职责和导入路径。第一阶段已实现[服务选择](harness-refactor.md)，第二阶段已实现[独立插件](plugin-packages.md)。已按 [D41](decisions.md#d41) 实施，验证范围见[验收报告](../reports/20270101-minimal-host-acceptance.md)。下文迁移表、“当前”与“旧版”均以实施前的 `d75862f` 为起点。现行布局见[项目架构](architecture.md)，执行顺序见[路线图 4.14](../product/roadmap.md#minimal-host)，取舍见 [D40](decisions.md#d40)。

```text
src/coding_agent/
├── host/             启动、授权、会话事务、执行与清理
├── plugin_runtime/   插件协议、发现、依赖、注册与撤销
├── plugins/          官方功能、服务实现和交互入口
├── bundles/          随包插件组合
├── profiles/         随包启动配置
├── sdk.py            Python 会话接口
└── __main__.py       python -m coding_agent 与 li-agent 的共用入口
```

**验收口径**　干净检出、源码发行包中对应的源码目录和安装包中的 `coding_agent/` 都要精确匹配上图，根 `__init__.py` 也计入。开发机运行后产生的 `__pycache__/`、旧缓存目录和包外的 `*.egg-info` 单独报告。不得用编辑器隐藏规则、路径别名或把原目录整棵移到 `host/` 下达标。

<a id="boundaries"></a>
## 1. 宿主负责哪些决定

一次 `minimal` 读文件请求可以用来检验拆分。入口交给宿主打开会话并校验绑定。宿主根据配置选择候选，插件框架核对来源并登记工具。Filesystem 提供 `read` 的参数与实现。宿主在调用前重新检查工作区和权限，先记录工具请求，再允许受控读取，保存结果与用量，最后释放本轮资源。删除 Todo 后这条链仍应成立。

| 位置 | 应当保留 | 应当拒绝 |
| --- | --- | --- |
| `host/` | 启动和配置优先级、工作区与身份、权限上限、审批、持锁提交、受保护暂停、计量和取消 | 直接导入具体插件、按命令名编写业务流程、解析检索结果、绘制侧栏 |
| `plugin_runtime/` | 声明和接口类型、发现、来源核验、冲突检测、服务解析、作用域和逆序撤销 | 反向导入宿主应用、决定业务开关、主动放宽权限、静态发现时执行插件 |
| `plugins/` | 功能实现、私有提示、工具、命令、前端展示、服务工厂 | 导入宿主编排或其他插件私有实现、自行批准操作、写入宿主持有的执行日志 |
| `bundles/`、`profiles/` | 组合引用、选择服务和预设。保留组合 `base`、`reader` 和启动模板 `reader` 的既有含义。`coding`、`minimal`、`review` 仍是预设 | 指定任意 Python 路径、给项目授权、覆盖已绑定会话 |
| `sdk.py`、`__main__.py` | 参数转换、交付事件和调用宿主 | 建立第二套循环、抢先载入全部前端或启动网络监听 |

导入方向保持 `coding_agent → agent_core → agent_ai`，应用仍可直接使用 `agent_ai`。模型协议留在 `agent_ai`，通用循环和事件留在 `agent_core`。两个底层包均不接收应用专用代码。应用内由入口调用宿主，宿主使用插件框架。插件通过框架公开的值类型和注入的操作工作，受信服务可以复用底层包。运行期由框架按已核验的清单加载插件，静态导入图和实际加载记录分别检查。

`host/` 按执行责任组织。例如 `bootstrap` 解析启动参数和配置，`runtime` 处理提交、恢复和运行一轮，`permissions` 复核授权，`lifecycle` 管理借用与清理，`session` 处理日志、身份、锁和回放。仅在出现独立职责时拆文件。每个留下的宿主模块都要能指出它保护的约束及覆盖该约束的测试。

<a id="migration"></a>
## 2. 从现有目录迁往哪里

以下路径以 `src/coding_agent/` 为根。保留 `plugin_runtime/`、`plugins/`、`bundles/`、`profiles/`、`sdk.py` 和 `__main__.py`，新增 `host/`。其余十项逐项退出顶层。

| 原位置 | 目标归属与拆分依据 |
| --- | --- |
| `app.py` | 新建、追加、恢复、切换与审批交给 `host/`。抽出按本轮授权执行的模型请求，Knowledge 通过这个操作发送经复核的内容，取消对 `app._session_config`、`app._context_policy` 的调用 |
| `config.py` | 用户配置、凭据选择、工作区绑定归宿主。只向服务传当前选择所需的值。插件仅获得其选项和受限操作 |
| `profile.py` | `HarnessProfile`、`Service` 等供服务解析器使用的类型归框架。用户文件读取、优先级、预设与会话核对归宿主。SDK 保留原导出 |
| `composition.py` | 随包资源定位与组合展开归框架。合并与 `manifest.py` 重叠的安装根定位，保留各自的大小、路径、引用、排序和循环检查 |
| `builtin/` | `inventory`、`registry`、`interfaces`、`providers` 和注册批次的通用部分归框架。操作授权、旧身份表和保留名称归宿主。插件定义命令、帮助和业务选项。框架只能接收已核定的权限 |
| `harness/` | 构建、执行前记录、轮次、服务选择、工作区与预设核对归宿主。子任务与组的业务编排归 `plugins/subagent`、`plugins/agents`。父子锁、预算、审批、交付证据与防重放留宿主 |
| `core/` | 拆分规则见下表。禁止直接更名为 `host/core/`，也不并入 `agent_core` |
| `prompts/` | 贡献收集和排序归框架。宿主提供当前可见的环境、项目规则与发送预算。编码指导及功能提示归各自插件。预览和实际发送共用同一组装结果 |
| `cli/` | 顶层命令路由、非交互参数、退出码和离线管理归宿主。聊天、全屏与 RPC 的实现归 `plugins/entry/` 下现有入口。共用显示代码限入口之间共享，输出脱敏与 JSONL 编码仅保留一份 |
| `__init__.py` | 最后处理。先迁出版本来源并验证包发现、资源和同名目录冲突，详见[发布边界](#packaging) |

### core 的拆分规则

| 当前模块举例 | 处理方式 |
| --- | --- |
| `session_log`、`security_log`、`delegation_log`、`session_scope`、`approval`、`security` | 由宿主维持日志格式、回放、绑定和提交顺序。离线查询历史时无需激活模型、工具或前端 |
| `session`、`memory_session`、`disk` | 会话一致性、文件锁和原子写入由宿主保障。磁盘和内存提供者各自管理后端差异。按需注入受限存取操作，借入的 `store` 仍由调用者持有 |
| `context`、`summary_input`、`metrics`、`images` | 预算与摘要策略归上下文提供者。宿主负责可发送视图的最后核验、图片能力检查、主请求和摘要的独立计量。回放所需的纯函数与插件发现隔离 |
| `file_access`、`safety`、`shell/`、`web`、`web_output` | 宿主负责路径检查、进程与网络授权、环境过滤和取消回收。工具参数、输出加工和私有规则归对应插件。共用受限操作通过接口传递 |
| `skills`、`skill_settings`、`prompt_templates`、`builtin_commands`、`ui_settings` | 发现后的功能处理与展示归对应插件，宿主保留可信配置、不可发送的本地命令和历史归属。功能缺失时仍拦截本地私有输入 |
| `extensions`、`packages`、`preset`、`project_rules`、`export`、`tools` | 扩展加载与生命周期归框架，应用安装授权、历史导出、脱敏、规则和预设约束归宿主。旧 Python 工具接口单独迁移，见[兼容表](#compatibility) |

**先用知识库问答验证这条调用链。** 当前 `plugins/knowledge/commands.py` 调用 `app` 的内部函数。迁移后，插件负责检索、组织问题与片段、核对引用。宿主提供一次受控请求，沿用[知识库约束](knowledge.md)。

- 已有会话时在锁内核验绑定，按主请求计量，问答不写入主对话。无会话时不持久化用量，启用会话预算或审计时须先打开会话。
- 在用户确认后、实际发送前撤权、更换目标或更改依据，请求数必须为零。发送后来源失效则隐藏回答，已发内容无法撤回。
- 取消后释放已取得的锁。移除 Knowledge 后 `/knowledge` 的正文不得误发给模型。通过后再推广到委派和其他功能。

**避免循环依赖。** 当前 `plugin_runtime/permissions.py` 回读 `builtin.policy`，`plugin_runtime/events.py` 回读 `core.extensions`，RPC 入口反向导入 `app` 与 `cli`。先把选择结果、有效性复核和受限调用交到使用方，再去掉反向导入。撤权与来源变化必须在使用时重新判定，启动时的快照不足以授权后续调用。共用纯函数需明确使用方和唯一归属，禁止新增无边界的 `common/` 或 `utils/`。

<a id="packaging"></a>
## 3. 严格七项的发布边界

[当前构建配置](../../pyproject.toml)关闭命名空间包发现，从 `coding_agent.__version__` 读取动态版本，控制台指向 `coding_agent.cli.main:main`。移除根初始化文件会同时影响这三处。建议先在一次性副本验证 **仅让应用根目录使用隐式命名空间包**。这样根目录无需初始化文件，但 Python 可能将多个位置合成一个包。其余子包继续显式初始化，保留插件目录的完整性检查。

1. 将版本常量移至宿主内可静态读取的独立模块，如 `coding_agent.host.version`，构建配置与 CLI 共用这一来源。入口改为 `coding_agent.__main__:main`，导入模块不得直接执行命令。检查源码、可编辑安装、wheel 元数据、`li-agent --version` 和 `python -m coding_agent --version` 一致。
2. 开启 setuptools 命名空间发现，精确包含 `agent_ai`、`agent_core` 及其子包和 `coding_agent` 根与图中五棵子树，排除缓存和纯资源目录。核对 `sdk.py`、`__main__.py`、清单、插件资源、组合和配置随源码包与 wheel 发布。清单文件和资源目录不能因打开命名空间发现而被误认成可运行插件。
3. 从明确的受信安装位置定位资源。停止依赖 `coding_agent.__file__`，也不能从 `__path__` 随意选第一个目录。宿主、框架、具体插件和组合必须来自同一安装。调用插件代码前校验父包、入口及已载入模块的来源，保留原有加载前后校验。出现混合来源时拒绝装配，不能从环境中另一份副本补齐已移除的功能。
4. 在独立解释器中测试单一安装、两份同名目录、旧普通包与新包共存、损坏清单和目录重定向。验证被拒绝的插件初始化代码从未运行。旧普通包可能在新入口启动前就被 Python 选中，须在安装或启动环境检查中识别，不能指望新入口拦截已发生的导入。只在独立环境做升级、降级和清理试验。

若无法保证同源、独立安装或兼容迁移，保留当前常规包，登记阻断原因。此时多出的根 `__init__.py` 仍计为未达标。不得为凑足七项放宽信任校验。

<a id="compatibility"></a>
## 4. 哪些接口保留，哪些需要迁移

| 调用方 | 迁移条件 |
| --- | --- |
| CLI、JSONL、RPC | `li-agent`、`python -m coding_agent` 保留参数、输出、退出码、流式脱敏、审批与取消语义。仅显式选择 TCP 时监听。RPC 在有效启动事件后绑定会话 |
| [Python SDK](../spec/sdk.md) | `coding_agent.sdk` 继续提供 `AgentSession`、`Config`、`AgentState`、`RunEvent`、`HarnessProfile`、`Service`。脚本在新装 wheel 上不改导入就能创建、订阅、取消与重开 |
| [现有工具注入](../spec/tools.md#应用注入bashoptions) | `coding_agent.core.tools` 是已记载的兼容入口。建议先在 `coding_agent.host.tools` 提供等价调用，逐一验证 `build_default_registry`、`BashOptions`、`create_bash_tool`、`create_local_bash_operations`，覆盖懒加载和缺少 Shell 时的行为。建议在过渡版本中同时验证新旧入口，完成仓内迁移后将旧路径移除列为不兼容变更并提供迁移说明 |
| 版本调用 | `from coding_agent import __version__` 在严格七项下不再成立。先迁移 CLI、测试与发布脚本。已安装的 Python 调用方改用 `importlib.metadata.version("Li-Agent")`，提前告知迁移方式 |
| 扩展、配置与历史 | 保持 `coding_agent.plugin_runtime` 的公开接口、插件 ID、服务版本、默认顺序、预设摘要和会话绑定。旧名称只用于归属与保护，不能恢复已卸载的实现 |
| 应用内部入口 | `coding_agent.app`、`coding_agent.config` 的外部调用优先迁往 SDK。原 `cli.rpc`、`cli.rpc_tcp` 的调用迁往显式 RPC 命令或受信入口选择。先核对所需能力，未覆盖的调用保留过渡入口，禁止提前删除 |
| 仓内调用 | 同步修改测试、子进程字符串、补丁目标、评测和脚本。重点查 `evals/runner.py`、`evals/token_baseline.py`、`scripts/replay_stream.py` 与安装测试。兼容期结束后禁止用 `sys.modules` 别名或导入钩子伪装旧目录 |

<a id="checks"></a>
## 5. 如何验收与回退

| 检查 | 独立判定 |
| --- | --- |
| 顶层与归属 | 对 Git 树、解包后的 sdist 和 wheel 分别比对七个名称及文件类型。核对旧模块、包装目录、重复实现与失效导入均已清除。逐项解释宿主剩余模块承担的约束 |
| 依赖与扩展 | 更新[架构测试](../../tests/architecture/test_dependencies.py)的旧路径和必测节点，空集合必须报错。覆盖相对、函数内和动态导入。新增普通示例插件只改插件目录、安装表、组合和测试。禁用、重复注册、撤权、失败与取消后均无残留回调 |
| 安装与删除 | 用全新环境分别从源码包和 wheel 安装，在仓库外运行 CLI 与 SDK。重跑[物理移除](../../tests/coding_agent/harness/test_package_removal.py)、[服务](../../tests/coding_agent/harness/test_installed_services.py)、[前端](../../tests/coding_agent/harness/test_frontends.py)及[来源完整性](../../tests/coding_agent/plugin_runtime/test_official_integrity.py)。逐个移除基线 33 个声明对应的插件并重建，核对实际加载路径。显式缺项必须报错，未选功能缺失不得影响无关入口。装回插件后按原绑定重开会话并实际使用该功能 |
| 进程入口 | 检查 `local_bash.py` 中 `parents[3]` 和 `coding_agent.core.shell.wsl_supervisor` 的旧假设。分别在适用平台实际启动并取消 WSL 监督进程、隔离插件进程和 PDF 提取进程。静态路径检查与平台实测分列 |
| 执行安全与回放 | 比较工具表、提示、事件和会话标识。验证先记录再执行、未决副作用不重放、`requires_approval`、`no_progress`、`interrupted_tools` 不可强制绕过。取消与异常后核对进程、模型流、写入、锁和借用实例 |
| 用户任务 | 复用[第二阶段矩阵](../product/roadmap.md#plugin-acceptance)与[隔离要求](../reports/20270101-plugin-acceptance.md#isolation)。真实模型只用仓库外独立合成项目和隔离用户目录，先检查祖先规则。核对读取、编辑后重开、摘要、私有问答与委派。离线、真实、失败和跳过分别报告 |
| 性能与回退 | 固定解释器、依赖、输入和冷启动条件，对比帮助、预览和首个响应的样本与中位数。每步保留可回退提交。相同合成会话按旧版 → 新版 → 旧版 → 新版重开，核对身份、累计用量、审批和未决记录。临时会话不落盘 |

回退时换回上一个已验证的程序包及配套入口，保留原日志，不改写用户历史。出现授权扩大、旧会话误续跑、来源混用、缺包误发或无法回退时停止切换。第三阶段不增加工作流、定时调度、新前端或新预设，也不改变默认启用范围。
