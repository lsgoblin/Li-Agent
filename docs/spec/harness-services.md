# 启动组合与服务接口

[操作示例](../product/manual.md#harness-profile) · [设计与生命周期](../design/plugin-services.md) · [可执行示例](../../tests/coding_agent/harness/test_profiles.py)

## 两种扩展入口

模型协议、循环、工具表、会话后端和上下文由可信宿主提供。`coding_agent.sdk` 导出 `HarnessProfile`、`Service`、`Config` 和 `AgentSession`。用户文件只允许选择内置实现。普通项目、包和用户插件继续通过 `PluginContext` 贡献工具、命令、提示、事件和策略。不能通过插件清单、项目设置或模型回复给自己授予宿主权限。

`Config.from_env()` 优先取 CLI 的 `--profile`，其次取用户 `settings.json` 中的 `harnessProfile`，最后沿用默认组合。命令行覆盖在该次命令结束时撤销。启动组合在 `~/.coding-agent/profiles.toml` 中以 `[profile.名称]` 定义，最多 64 KiB。目录和文件均不能是符号链接。标识以小写英文字母开头，可含小写字母、数字、下划线、连字符和点分段，总长至多 128。含点的名称使用 TOML 引号。未配置的键使用默认值。

| 键 | 默认实现 | 可选实现或含义 |
| --- | --- | --- |
| `bundles` | 省略时保留历史候选与顺序 | 随包组合名列表。空列表不提供内置候选 |
| `entry` | `builtin.entry.chat` | `builtin.entry.fullscreen`、`builtin.entry.rpc`。仅在显式指定 `--profile` 且省略命令时选择入口，RPC 仅使用标准输入输出 |
| `loop` | `builtin.loop.default` | `builtin.loop.serial` 让支持并行的工具也按请求顺序串行运行 |
| `session_store` | `builtin.session.disk` | `builtin.session.memory` 在句柄或连接内保留会话，关闭后不能用 ID 在其他进程重开 |
| `tools` | `builtin.tools.default` | 提供每轮声明与执行所用的空注册表 |
| `context` | `builtin.context.default` | 默认组合依赖 `context.policy` 与 `context.summary`，分别由 `builtin.context.budget` 和 `builtin.context.summary` 提供 |
| `models.openai` | `builtin.model.openai` | Chat Completions 兼容协议 |
| `models.responses` | `builtin.model.responses` | Responses 协议 |
| `models.anthropic` | `builtin.model.anthropic` | Anthropic 原生消息 |
| `models.gemini` | `builtin.model.gemini` | Gemini 原生消息 |
| `preset` | 新会话为 `coding` | 同名预设按原规则查找。显式 `--preset` 优先，不能改变已绑定会话的预设 |

`li-agent services` 对所有内置协议进行静态检查，输出提供者标识和配置中的预设名。此命令不加载项目预设、不检查端点凭据。执行时按实际操作解析所需服务。`history` 等离线命令直接查看持久日志，不需要模型组合可用。`--temporary` 强制新建内存会话。程序显式传入的 `store` 优先于工厂，由调用者保持其生命周期。

## 组合与引用

没有用户 profiles.toml 时可使用随包的 [reader](../../src/coding_agent/profiles/reader.toml)。有用户文件时只按文件选择，不回退到其他组合。项目不能提供 Bundle。CLI 可用 `li-agent --profile reader services` 查看引用路径与服务提供者。聊天中使用 `/plugins info builtin.filesystem` 检查引入路径和可用状态。

每份随包组合文件最多 64 KiB。按列表顺序先展开 includes，再处理 plugins。最多 32 层、4096 次引用。同一 ID 保留所有路径，轮次只装配一次，所有引用随该轮一起结束。未知名称、循环、重定向和缺失实现均报告引用路径。组合只是候选范围，不能开启 Todo、取得记忆授权或给用户扩展授信。显式列表与预设、宿主开关和权限取交集，禁用优先。显式组合顺序参与有效业务插件的历史绑定。

原有服务 ID 和版本保留旧摘要规则。新增受信实现或版本变化额外绑定服务标识与版本。更换安装包后重启进程。用户不能在配置文件里指定 Python 路径。

## Python 宿主

下面的示例为同一套通用循环注册一个新实现。可将配置交给 `AgentSession`。安装服务本身不会发请求。

```python
from dataclasses import replace
from functools import partial

from coding_agent.sdk import AgentSession, Config, HarnessProfile, Service


def serial_loop(dependencies):
    return lambda run: partial(run, serial_tools=True)


def make_session(config: Config):
    provider = Service("local.serial", "loop", serial_loop)
    profile = HarnessProfile(
        name="embedded",
        providers=(provider,),
        bindings=(("loop", "local.serial"), ("session_store", "builtin.session.memory")),
        preset="minimal",
    )
    return AgentSession(replace(config, harness=profile, preset=profile.preset))
```

`Service(plugin_id, name, create, requires=(), optional=(), version=1, scope="application", activate=None)` 中，`name` 是服务名，`plugin_id` 是来源。宿主注入的实现不能使用 `builtin`、`user`、`project`、`package` 命名空间。选择关系写成 `(服务名, 来源)`，每个服务最多选择一次。一份提供者可以实现多个不同服务。同一对标识不能重复登记。

- [依赖解析](../../src/coding_agent/plugin_runtime/services.py)只遍历所需服务，按声明顺序先处理必选项，再处理可选项。依赖缺失、循环、版本不兼容、来源冲突和多候选无法确定时均在创建前拒绝。缺省的循环和存储有明确默认值。可选依赖未注册且未显式选择时才允许省略。
- `create` 同步接收只读的直接依赖映射，返回无状态实现或工厂。模型适配器、上下文与存储需要在轮次外使用，必须支持应用级解析。应用级服务不得引用轮次实例。工厂按解析操作调用，不保证单例。
- `scope="turn"` 可提供 `activate(value)`，返回异步上下文管理器。预览跳过激活。执行时依次激活，完成后一次发布所需的根服务。失败、取消和退出都撤销发布并逆序清理。借用的扩展由原持有者释放。注入 Python 与应用在同一进程运行，必须完全受信。
- 模型实现遵循 [ModelAdapter](../../src/coding_agent/plugin_runtime/providers.py)，接受目标参数和协议传输函数，提供流及历史检查，可附加目录与档位探测。主请求和摘要共享协议，分别计量。循环服务接收默认 `run`，返回同一调用约定的异步函数。注册表工厂返回新的 `ToolRegistry`，不得缓存其他轮次的工具。
- 只允许发送宿主已核验的消息副本。循环遗漏启动或发送决策时，执行入口补做检查。工具须先记录请求批次，只能按已登记的调用 ID、名字和参数执行一次。检查点核对工具顺序和结果。审批、未决记录、取消与恢复仍遵循[审批契约](approval.md)。
- 内置组合沿用旧预设摘要。注入自定义服务时额外绑定声明与选择。移除或改换这些提供者后，原会话拒绝续跑。宿主应为行为不兼容的实现分配新标识。相同标识的任意 Python 源码变化不会被自动识别。

使用 dataclasses.replace 切换组合时，已有配置上的预设字段也会被复制。示例显式指定新预设，避免沿用旧值。已有会话继续受原绑定限制。RPC 只在收到当前会话的启动事件后绑定连接，启动事件缺失或标识错误时拒绝新绑定。

详细测试见[依赖故障与取消](../../tests/coding_agent/plugin_runtime/test_services.py)、[替代循环](../../tests/coding_agent/harness/test_logged_tools.py)、[真实入口联调](../../tests/coding_agent/test_harness_live.py)。

## 发行包清单

[静态读取器](../../src/coding_agent/plugin_runtime/manifest.py)只从安装目录的 `plugins/<ID 去掉 builtin 前缀后的分段>/plugin.toml` 读取最多 64 KiB 的 UTF-8 清单。清单不可指定来源。入口固定为 `plugin.py:register`。版本、API、静态能力、命令帮助、工具名及服务主版本须通过校验。命令和工具分别需要 commands 和 tools，动态 MCP 前缀保留。只有宿主指定的服务目录可声明 provides。

`explicit` 要求显式选择。可选的 `session_key` 限制会话键，`restricted` 指定拒绝子会话或限项目写入时使用工具。清单本身不构成授权或挂载。

[受信装配表](../../src/coding_agent/plugins/catalog.toml)分开业务和服务候选。无效候选保留诊断，显式选用缺失实现时拒绝创建轮次。命令、工具使用同一注册批次校验。会话键操作只在当前工具授权内或当前只读命令持锁内有效。旧会话工具名和命令名独立保留，外部入口不得占用。

命令的只读事实和操作按登记来源核验。`operations` 由安装包提供，允许会话规划切换、绑定指定的只读预设或读取计量。会话键的展示回调只能读取当前持锁会话，不能取得存储句柄。启用插件不会绕过预设、只读限制或上级强制规划。

文件访问与 Shell 的宿主参数在模型参数以外绑定，模型不能覆盖批准状态、工作区、输出过滤、权限等参数。Web 插件只取得已绑定的传输和释放登记函数。MCP 在受信接口登记时不连接外部进程。工具准备时、执行前以及审批通知返回后复核来源。旧扩展即使在对应内置工具未选中时也不能占用历史名称。

## 数据和委派接口

记忆工具注册仅取得绑定的工厂，私有提示注册仅取得当前授权的文本生成操作。具有私有输入的提供者在请求预留后复核原文，失败时停止发送。知识库问答交给[宿主受控请求](../../src/coding_agent/host/requests.py)的 `private_answer`，只接受本次确认的片段和问题，固定空工具列表。宿主保留预算、计量与关闭顺序。响应结束后再次检查来源和引用。

任务组按 `delegation@1` 请求单项委派接口，只有宿主指定的提供者可以实现。角色定义随委派插件安装，端点、上级权限、工具记录和子会话锁由宿主核验。停用后仍可查看或停止已在运行的组，不能新建或补交。仅用于本地管理的插件不追加到旧版会话摘要。

## 核心服务候选

模型协议、会话后端、循环、工具表和上下文均由 [安装目录](../../src/coding_agent/plugins/catalog.toml) 的 services 列表提供。解析时只读清单，按需要的服务追踪依赖和作用域。选中后再加载对应工厂，同时核对提供者、版本、作用域和依赖。提供者失效时只阻止依赖它的操作。业务插件和本地插件不能加入这些候选。

模型和上下文使用应用级工厂，底层协议仍在 agent_ai。session_store 只能提供受控存储。临时模式固定使用内存实现。循环和工具表通过轮次接口取得宿主批准的操作，结束时逆序释放。主请求和摘要共用所选协议，沿用两套用量记录。

## 前端与来源复核

普通终端、全屏和 RPC 作为单选 entry 服务发布。显式子命令优先，组合入口只允许宿主列出的命令与固定参数。RPC 默认使用标准输入输出，TCP 仅由显式监听参数启用。宿主核对入口后，由普通终端或全屏入口按需加载共用的交互会话。RPC 在读取传输实现前后复核来源。SDK 直接使用应用入口。插件框架只处理协议、发现、依赖、注册与撤销。宿主在加载和复用时检查项目授权、保留名称与配置快照，按轮次绑定存储与工具执行权限。

进程发现时保存清单、入口、包初始化文件、同目录与父包共享 Python 实现的原始字节与文件身份。注册前后复核已有快照，复用前端和延迟加载 RPC 传输时再次核验。校验不覆盖任意嵌套资源、字节码或进程内任意 Python 副作用。安装目录和宿主提供者仍须受信。更新实现后需重启。

## 终端命令清单

安装包可在 `plugin.toml` 的 `[terminal]` 表声明命令名、帮助和排列位置。宿主按 `before` 放在指定宿主命令前，按 `visibility` 区分已配置与已选中。可选依赖通过 `detail_plugin` 选择帮助中的补充内容。清单只影响展示和名称保留，执行前仍须检查当前组合、授权与依赖。缺包时保留受保护名称，私有命令不得回落为模型输入。
