# Todo 独立插件迁移试点

**迁移对照 · HAR-R7～R9**　以 `a909d2b` 为基线。实际入口为[注册函数](../../src/coding_agent/plugins/todo/plugin.py)和[清单](../../src/coding_agent/plugins/todo/plugin.toml)。清单约定见[独立插件设计](plugin-packages.md#manifest)，阶段范围见[计划](../product/roadmap.md#plugin-migration)。

**完成标准**　在隔离副本里移除 Todo 目录及其装配引用，重新安装后，其他功能仍能启动、读取文件和追问。装回同一版本后，原会话能用 `/todo` 读出原清单。两个方向都无需修改宿主代码。

<a id="baseline"></a>
## 1. 基线中需要拆开的依赖

基线检查已在隔离进程中分别模拟两个旧包缺失。`cli.main` 和 `sdk` 仍能导入，但 `minimal` 预览都会在 [register_tools](../../src/coding_agent/builtin/contributions.py) 第 37 行集中导入时抛出 `ModuleNotFoundError`。正常对照只发布 `read`。因此移除测试必须实际进入轮次，另建 wheel 验证物理删除。

| 当前位置 | Todo 依赖与迁移去向 |
| --- | --- |
| [内置清单](../../src/coding_agent/builtin/registry.py) | `BUILTINS` 固定 ID、版本、能力和顺序，`TOOL_GROUPS` 固定工具归属与位置，`PLUGIN_COMMANDS` 固定命令和帮助，`CommandAction.TODO` 指定专用动作。迁走声明和帮助，撤去专用动作 |
| [启用策略](../../src/coding_agent/builtin/policy.py)与[轮次过滤](../../src/coding_agent/harness/runtime.py) | `selected` 对 Todo 默认关闭，轮次按名称剔除子会话和工作区受限的工具。改用通用的显式选择、作用域和权限约束 |
| [贡献装配](../../src/coding_agent/builtin/contributions.py)与旧 `builtin/todo` | 集中导入 Todo，`task_storage` 绑定固定键，入口发布工具说明、使用指导和命令解析。由插件申请受限操作并注册 |
| 旧 `tools/todo` | 工厂、参数声明、校验、读写和进度格式移入插件。每次创建独立参数副本，沿用异步磁盘调用 |
| [命令分发](../../src/coding_agent/builtin/commands.py) | 直接导入工具和解析函数，按名称传入会话存在性，再匹配来源与动作、持锁读取。迁走解析和格式化，宿主统一核对来源与会话、执行受限读取 |

集中表的消费者也须迁移。按下列用途区分可用能力和历史名称，不能只删表项。

- [工具注册](../../src/coding_agent/harness/tool_registry.py)、[执行授权](../../src/coding_agent/plugin_runtime/permissions.py)、[角色筛选](../../src/coding_agent/harness/subagent_roles.py)、[轮次能力](../../src/coding_agent/harness/capabilities.py)及[提示生成](../../src/coding_agent/prompts/builder.py)读取已核准的声明和本轮工具表。
- [Chat](../../src/coding_agent/cli/chat.py)、[帮助与保留名](../../src/coding_agent/core/builtin_commands.py)、[插件诊断](../../src/coding_agent/cli/plugin_view.py)和[隔离工具](../../src/coding_agent/plugin_runtime/isolated.py)分别核对可见项与名称冲突。[安全记录](../../src/coding_agent/core/security.py)还要能识别旧工具来源。
- [预设摘要](../../src/coding_agent/core/preset.py)按顺序纳入已选插件的 ID 和版本。[摘要输入](../../src/coding_agent/core/summary_input.py)里的 `todo` 是普通文本匹配词，保留原语义。

<a id="migration"></a>
## 2. 按阶段迁移

### R7　固定契约和对照样本

1. 在独立工作区固定默认关闭、显式开启、显式停用三套输入。记录预设摘要、工具顺序及参数、提示段、帮助、审计来源和任务数据。分别留存可重开的磁盘会话与临时会话的行为结果。
2. 保留 `builtin.todo`、`/todo`、`todo` 和 `tools`、`commands`、`storage` 三项能力。基线版本为 `0.1.0b1`。插件排序在 Search 与 Plan 之间，工具排序在 `find` 与 `memory` 之间。目录名、扫描顺序和停用项不得改变同一有效组合的摘要。
3. 冻结[会话键](../../src/coding_agent/plugin_runtime/storage.py)的原编码与输入顺序。依次为插件 ID、来源 `builtin`、作用域 `session`、已绑定项目根、会话存储根、会话 ID 和键 `tasks`。保留原数据格式和磁盘位置。临时数据仅使用持锁的内存实例。
4. 在独立副本复现上述缺包场景，分别检查加载命令和构建工具表。用清单样本对比源码包与 wheel 的静态描述，覆盖字段缺失、版本不兼容、入口越界和项目冒用官方来源。此阶段不切换生产入口。

### R8　统一发现与撤销

1. 旧内置描述、受信安装目录的静态清单和现有用户、项目与包候选共用冲突检查，各自保留原有信任规则。发现阶段不导入实现。先核对来源、名称和依赖，再按需加载。禁止重复发布同一 ID 或注册未声明的能力。
2. 将名称保留和历史审计识别独立于当前安装列表。禁用或移除后，外部插件仍不能接管 `builtin.todo`、`/todo` 或 `todo`。保留名不产生可见命令、工具或执行权限。
3. 由宿主统一提供当前插件、当前会话和指定键的受限访问。每次核对工作区身份、有效选择、会话锁与操作权限。命令只能请求读取。工具写入仍须通过本轮授权、执行前记录与结果提交。不得向插件提供完整配置、存储对象或任意路径。
4. 注册失败时撤销候选贡献。停用时阻止新调用，处理在途操作并释放旧入口。预览、过期回调和退出持锁范围的任务均不能读写。先用旧入口验证这些约束。

### R9　一次切换 Todo

插件目录为 `src/coding_agent/plugins/todo/`。只有注册入口接触注册上下文。

| 文件 | 职责 |
| --- | --- |
| `plugin.toml` | 声明身份、版本、能力、静态名称和入口 |
| `__init__.py` | 保持无副作用，导入包时不注册、不读会话 |
| `plugin.py` | 通过 `plugin.py:register` 按需登记命令、工具及其指导，申请本插件的会话键 |
| `tools.py` | 定义工具和状态校验，读出或整体替换清单，复用进度格式 |
| `commands.py` | 解析无参数的 `/todo`，根据是否已有会话请求读取，展示返回的任务 |

将目录加入受信安装根的装配清单，同时撤去旧目录、集中导入、专用动作和按名称判断的分支。同步调整[打包配置](../../pyproject.toml)，确保父包可发现、清单随 wheel 安装。将[直接导入旧工厂的测试](../../tests/coding_agent/test_builtin_registry.py)拆成通用注册隔离测试与插件自身的工厂测试。命令测试改从候选入口注入处理函数，保留最小授权断言。此步不依赖 R13 的 Bundle。

<a id="checks"></a>
## 3. 验收矩阵

[先行试点](../history/log-20270101-plugin-packages.md#har-r9)记录移除和装回时的真实请求。[发布验收](../reports/20270101-plugin-acceptance.md)记录最终版本的复验。

核验结果见[验收记录](../history/log-20270101-plugin-packages.md#har-r9)。每项记录配置、实际调用和写入次数、预期与实测差异。

| 场景 | 通过条件 |
| --- | --- |
| 正常使用 | 宿主或预设显式选择后，双方允许列表取交集，禁用优先。工具无参数读取，传 `items` 整体替换，空列表清空。`/todo` 持锁查看同一份清单，不发模型请求。仅隐藏写工具时，按原有命令权限单独核验只读查询 |
| 无效输入 | 无会话或命令带参数时报错。超过 100 项、空白或超过 500 字的任务、额外字段及非 `pending`、`in_progress`、`done` 状态均拒绝，原数据不变 |
| 范围与撤权 | 只读、规划、仅限项目写入和子会话不发布该工具或指导。另一项目、另一会话、工作区被替换、命令伪造、未持锁或撤权后复用旧回调，均不能取得原清单或写入 |
| 禁用与失败 | 帮助、补全、模型声明、提示、执行表均无残留。模拟注册中断、取消和清理失败，不重复注册或写入，不把未完成任务标为完成 |
| 干净安装 | 在空环境中安装完整 wheel，从源码树外运行，排除可编辑安装与源码搜索路径。核对清单入包、默认关闭、显式启用、命令与工具互读。空业务插件目录仍可查看历史，缺少显式必需项时诊断并拒绝执行 |
| 真正移除 | 另取隔离副本，仅删目标目录和受信装配清单中的引用，清理旧构建产物后另建 wheel。核对包内无该实现，换空环境安装。保留文件插件，验证启动、读取与追问。无导入错误、工具、命令、提示、订阅或可用旧回调 |
| 旧会话与装回 | 未选 Todo 的会话照常继续。缺失原绑定的 Todo 时可只读查看历史与审计，拒绝追加。装回同版后按原身份重开，摘要和清单一致。临时会话不落盘，不要求跨进程恢复 |

沿用[任务与规划](../../tests/coding_agent/builtin/test_plan_todo.py)、[命令授权](../../tests/coding_agent/builtin/test_contributions.py)、[提示装配](../../tests/coding_agent/prompts/test_assembly.py)、[取消](../../tests/coding_agent/test_beta_vision.py)和[预设恢复](../../tests/coding_agent/harness/test_presets.py)用例。新增目录移除、旧数据互读和[依赖方向](../../tests/architecture/test_dependencies.py)检查。模型行为另用真实请求验证，离线注入只证明本地边界。

<a id="rollback"></a>
## 4. 回退

任一权限扩大、名称被接管、摘要漂移、原清单丢失、重复写入或无插件安装失败均阻断切换。停止新调用，收齐在途结果或保留未决状态，释放锁和插件资源。恢复上一版匹配的发行包与装配清单，按原根目录和原会话 ID 重开，核对旧版写入、新版读取并更新、旧版再读的结果。全程单版本持锁写入，保留原日志、审批标识与计量，不改写摘要、不清空任务、不重放未决操作。
