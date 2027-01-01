# Li-Agent 产品说明书

本文以 Windows / PowerShell 示例为主。源代码环境使用 `uv run li-agent`，安装 wheel 并激活虚拟环境后可直接使用 `li-agent`。

项目现名 **Li-Agent**，安装包和命令为 `li-agent`；Python 模块入口 `python -m coding_agent`、用户规则目录 `~/.coding-agent/` 和已有会话存储保持兼容。本机目录仍为 `D:\test\coding-agent`，目录重命名因占用暂缓。

## 1. 产品用途

coding-agent 是 Python 实现的终端编程 Agent，定位为可日常使用的完整终端产品。你用自然语言描述任务，它通过模型决定何时读取文件、修改代码和执行命令，并把工具结果带回后续对话。可用于理解项目、修复问题、实现功能及运行测试。

目前可用的操作包括持续对话、实时查看正文与工具状态、中止任务、保存和重新打开会话、分叉历史、携带分支摘要、压缩上下文，以及导入和导出记录。核心流程已通过真实模型验收；产品仍在开发，完整功能状态见 [功能清单](features.md)。

工具会实际修改文件、运行程序。模型回答“完成”仅表示该轮正常结束；验收代码仍需查看差异、测试输出和实际运行结果。

## 2. 安装和首次启动

使用预发布版可按 [README 安装 wheel](../../README.md#安装预发布版)。通过 `uv tool install` 安装后，直接用 `li-agent` 替换下文的 `uv run li-agent`。可选依赖的 `uv sync` 命令适用于源码环境。

### 2.1 准备环境

准备 Python 3.12 或更高版本、uv，以及支持工具调用的模型接口凭据。Windows 使用 Bash 执行命令，建议安装 Git for Windows 并使用其中的 Git Bash。

以下命令在开发仓库目录执行：

```powershell
Set-Location D:\test\coding-agent
uv sync
uv run python scripts/check_installation.py
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
```

安装检查应输出唯一的 `coding_agent` 目录。若提示来源冲突或旧版普通包优先，使用独立虚拟环境，清除指向其他检出的 `PYTHONPATH` 设置，再安装目标包和配套命令。相同版本号之间切换 wheel 时使用 `uv pip install --reinstall <目标 wheel 路径>`。保留原会话目录。[Python 导入迁移](../spec/sdk.md#第三阶段的-python-导入迁移)列出旧版工具注入和版本读取的替换方式。

用文本编辑器打开 `.env`，填写自己的 API key、服务端点和模型 ID。模型 ID 必须是所用服务实际提供的名称；示例文件中的默认值不保证适用于你的账号。不要把真实凭据复制到聊天、截图或提交记录中。

建议把工具工作区与开发仓库分开。例如，在 `.env` 中设置：

```dotenv
AGENT_WORKSPACE=D:/test/agent-playground
AGENT_SESSION_DIR=.agent-sessions
```

工作区目录必须已经存在。程序从**启动时的当前目录**读取 `.env`，因此保持在 `D:\test\coding-agent` 启动，再通过工作区设置指定要操作的项目。

<a id="cli-setup"></a>

#### 启动与维护

`li-agent --version` 与 `python -m coding_agent --version` 显示相同的本地版本。`li-agent --help` 按用途列出命令。输入和输出都是终端时，直接运行 `li-agent` 进入 `chat`。任一端被重定向时，裸命令向 stderr 提示并返回 2，不读取输入。需要执行管道任务时显式用 `li-agent run --stdin`。

首次配置也可跳过复制模板，在可信启动目录运行 `li-agent init`。输入可信的 HTTP(S) 端点和模型 ID，确认后新建 `.env`，已有文件会保留。不要把凭据嵌入 URL 或模型 ID。向导不收集密钥，请在进程环境设置 `AGENT_API_KEY`。已有进程凭据可能用于所填端点。

| 命令 | 作用 |
| --- | --- |
| `li-agent doctor -w .` | 离线检查启动配置、端点格式、工作区和会话目录权限。通过返回 0，异常返回 2。不会试写、连接服务或确认密钥有效性 |
| `li-agent config show -w .` | 按新任务配置层级显示模型、工作区、预算和重试次数，隐藏端点与密钥。省略 `-w` 使用配置的工作区。凭据来源见 `credentials` |
| `li-agent config model MODEL_ID` | 交互确认后更新用户设置文件顶层的 `model`，保留其他设置。用 `li-agent config model --unset` 清除。进程和 `.env` 中的 `AGENT_MODEL` 均优先 |
| `li-agent update` | 仅显式检查 CLI 更新来源。尚无已确认的发布源，返回 1 并提示无法比较，不联网或安装。扩展包另用 `packages update` |

用 `li-agent --shell zsh --show-completion` 预览补全，用 `li-agent --shell zsh --install-completion` 在 `~/.coding-agent/completions/` 新建脚本，按提示执行 `source ~/.coding-agent/completions/li-agent.zsh`。Zsh 需先启用 compinit。也支持指定 `bash`、`fish`、`pwsh` 或 `powershell`，省略时读取 `SHELL`。PowerShell 用 `. ~/.coding-agent/completions/li-agent.ps1` 加载。安装操作不会覆盖同名脚本、修改启动文件或调整执行策略。

### 2.2 完成第一轮对话

```powershell
uv run li-agent chat --workspace D:/test/agent-playground
```

启动新对话时，欢迎页沿用终端背景色，显示立体 `LI-AGENT` 字标、工作区和模型。工作区预填 `--workspace` 或默认目录，可直接修改，按 Ctrl+Space 补全目录。按 Tab 切换到模型，再按 ↑ 或 ↓ 选择已配置的模型。按 Enter 确认并进入对话，按 Ctrl+C 可退出欢迎页。

进入对话时，立体字标按当前终端尺寸打印一次。后续内容接在下面，字标随终端历史自然滚动。首条消息使用选中的目录和模型。选择的非默认模型随会话保存。用 `--session` 或 `--continue` 打开已有会话时，直接使用会话绑定的工作区与已有模型设置。

在消息框中输入并提交下面这条消息。

```text
先查看当前目录，告诉我有哪些文件，暂时不要修改。
```

正常情况下，你会看到等待模型、正文以及工具开始和结束等信息。一轮结束后可继续追问：

```text
读取其中的 README，说明这个项目怎么运行。
```

首次任务创建后会得到会话 ID。输入 `/session` 查看信息，输入 `/exit` 退出。以后用实际 ID 重新打开：

```powershell
uv run li-agent chat --session SESSION_ID
```

`SESSION_ID`、`NEW_ID` 和后文的数字编号都是占位示例，请替换为程序实际显示的值。`uv run python -m coding_agent` 与 `uv run li-agent` 使用同一入口。

## 3. 配置参考

同一设置按 **显式 CLI > 进程环境 > 启动目录 `.env` > 可信项目设置 > 用户设置 > 默认值** 取值，以每个设置实际支持的来源为准。旧单端点连接需要 `AGENT_API_KEY / AGENT_BASE_URL / AGENT_MODEL`，模型也可由用户设置提供。独立服务商的连接方式见[模型切换](#12-模型切换与运行指标)。缺失或空白时会列出配置项并停止启动。`.env` 只向进程补入尚未设置的变量，空白的进程变量也会阻止同名 `.env` 值回退。这也保留了 `NO_PROXY` 等变量的现有用法。

| 配置项 | 默认值 | 用途 |
| --- | --- | --- |
| `AGENT_API_KEY` | 必填 | 模型服务凭据。用 `credentials` 查看生效来源和本地状态，导出过滤环境与 `.env` 两个来源 |
| `AGENT_BASE_URL` | 必填，无默认值 | OpenAI Chat Completions 兼容接口地址，按服务实际要求填写 |
| `AGENT_MODEL` | 必填，无默认值 | 模型 ID，需核对账号可用名称 |
| `AGENT_FALLBACK_MODELS` | 空 | 同一端点/凭据下允许切换的模型，逗号分隔；不会自动回退 |
| `AGENT_IMAGE_MODELS` | 用户模型的 `imageInput` 声明 | 已确认支持图片输入的模型白名单，逗号分隔；显式设置（含空值）覆盖用户声明 |
| `AGENT_WORKSPACE` | `.` | 新会话的工具工作区 |
| `AGENT_SESSION_DIR` | `.agent-sessions` | 会话目录，相对路径按启动目录解析 |
| `AGENT_CONTEXT_TOKEN_BUDGET` | 基础配置 `40000` | 应用上下文总预算 |
| `AGENT_MAX_OUTPUT_TOKENS` | 不设置 | 仅显式设置时限制 `run`、`rpc` 等入口的单次输出。`chat` 和 `resume` 由服务端决定上限 |
| `AGENT_CONTEXT_SAFETY_MARGIN` | `4000` | 输入预算中预留的安全余量 |
| `AGENT_CONVERGENCE_HINTS` | `false` | 设为 `true` 后，同一验证结论累计三次且没有新增证据时，向模型提示补测或交付。原有停止条件优先。见[收敛提示与浏览器验收](../history/log-20261214-convergence-browser.md) |
| `AGENT_USE_SUMMARY` | `true` | 超预算时尝试自动生成历史摘要 |
| `AGENT_BASH_PATH` | 自动查找 | Bash 可执行文件路径 |
| `AGENT_BASH_FALLBACK_ENCODING` | 不设置（UTF-8） | 显式指定整个输出流的兼容编码，如 gbk；不自动猜码 |
| `AGENT_DISCOVERY_TOOLS` | `false` | 是否启用 grep、find、ls |

布尔配置仅接受 `true` 或 `false`。`run`、`rpc` 默认省略 `max_tokens`，服务端决定输出上限。默认总预算 40,000 时，本地预留 4,000，扣除安全余量后输入预算为 32,000。总预算 1,000,000 时预留 32,000，按默认安全余量计算可输入 964,000。若曾从旧模板复制 `AGENT_MAX_OUTPUT_TOKENS=4000`，删除该行及设置文件中不需要的 `runtime.maxOutputTokens` 后重新启动。追问或恢复也可复用上次计量。如果上一主请求成功报告输入用量，且模型、端点、推理档位、发送前缀和工具定义均未变化，应用用已报告输入加新增消息粗估判断是否需要压缩。首次发送、换模型或没有可复用用量时，按完整视图粗估。实际模型窗口和服务端输出上限以所用服务公布的规格为准。图片按张数乘以本地保守常量加入同一有效输入预算，实际图片计费以所用服务为准。

默认不限步数，主循环照常累计模型请求步数。`run`、普通或全屏 `chat`、`resume` 和 `rpc` 接受 `--max-steps N`，只有传入正整数才为本次命令设定每轮上限。

### 聊天与接续的 token 预算

普通及全屏 `chat`、聊天内 `/resume` 和独立 `resume` 的请求省略 `max_tokens`。单次输出上限由模型服务端决定。

本地计算输入预算时，从总预算扣除 32,000 token 的输出预留和配置的安全余量。总预算默认 100,000，安全余量默认 4,000，对应 64,000 token 的有效输入预算。聊天底栏显示输入预算和输出预留，`diagnose` 可查看最近请求的预算及来源。

### Bash 启动与编码

Windows 找不到 Bash 时，可在 `.env` 中指定实际路径：

```dotenv
AGENT_BASH_PATH=D:/Git/bin/bash.exe
```

默认使用增量 UTF-8 解码，跨块中文/emoji 保持完整，非法字节替换为 �，开头的 UTF-8 BOM 按 Pi 规则消耗。原生命令确实输出其他编码时，可显式设置兼容编码，例如 `gbk`，该编码用于整个输出流。启用 grep、find 时，还需要 PATH 中能找到 ripgrep 的 `rg`。grep 跳过有多个硬链接的文件，直接指定这类文件会被拒绝。文件缺少匹配结果时请核对[路径限制](../spec/tools.md#宿主权限)。

已有会话始终使用其保存的工作区；修改默认工作区不会迁移旧会话。命令行中需要明确选择项目时，建议填写绝对工作区路径。

### 本地凭据状态

`uv run li-agent credentials` 离线查看 `AGENT_API_KEY` 的生效来源和本地状态。来源为 `process_env`（进程环境）、`dotenv`（启动目录的 `.env`）或 `none`；本地状态为 `configured`（非空）、`blank`（显式为空）或 `missing`（未配置）。进程变量为空时优先级不变，仍覆盖 `.env` 中的值。凭据随当前进程使用于配置的同一模型端点，选模或切换会话工作区不会从项目设置加载另一份密钥。

检查只返回状态，服务端有效性显示为 `endpoint_status=unknown`。读取 `.env` 失败时报告状态未知，退出码为 2。运行收到 HTTP 401 时会提示当次认证被拒，并引导核对来源、凭据和端点。诊断、脱敏导出、JSONL 事件与错误信息过滤已知的凭据值。用于恢复的原始会话正文和业务工具日志仍按会话规则保存，分享时可先使用脱敏导出。

### 用户与项目设置文件

用户设置在 `~/.coding-agent/settings.json`，项目设置在有效工作区的 `.coding-agent/settings.json`。两处都接受 64 KiB 以内的 UTF-8 JSON 对象，运行参数写在 `runtime` 中。例如，用户文件写入 `{"runtime":{"useSummary":true}}`，项目可用以下配置关闭摘要并调整预算。

```json
{
  "runtime": {
    "useSummary": false,
    "contextSafetyMargin": 0,
    "contextTokenBudget": 32000,
    "modelMaxRetries": 1,
    "discoveryTools": true
  }
}
```

两个作用域均支持以下运行参数；同名字段按用户 → 受信项目 → 环境变量的顺序覆盖：

| 文件键 | 类型与范围 | 可覆盖的较高优先级来源 |
| --- | --- | --- |
| `runtime.useSummary` | JSON 布尔值 | `AGENT_USE_SUMMARY` |
| `runtime.contextSafetyMargin` | 大于等于 0 的整数 | `AGENT_CONTEXT_SAFETY_MARGIN` |
| `runtime.contextTokenBudget` | 大于等于 1 的整数，且须大于输出预留（或显式上限）与安全余量之和 | `AGENT_CONTEXT_TOKEN_BUDGET` |
| `runtime.maxOutputTokens` | 大于等于 1 的整数 | `AGENT_MAX_OUTPUT_TOKENS` |
| `runtime.modelMaxRetries` | 0～10 的整数 | `AGENT_MODEL_MAX_RETRIES` |
| `runtime.discoveryTools` | JSON 布尔值 | `AGENT_DISCOVERY_TOOLS` |

加载旧设置文件时会忽略 `runtime.maxSteps`。

用户文件顶层还接受 `model`、`fallbackModels`、`bashPath` 和 `bashFallbackEncoding`，仅作为环境变量缺失时的默认值：`AGENT_MODEL`、`AGENT_FALLBACK_MODELS`、`AGENT_BASH_PATH`、`AGENT_BASH_FALLBACK_ENCODING` 优先；环境变量显式为空时不会回退到用户默认值。`model` 必须是非空字符串，`fallbackModels` 是非空模型名数组且模型名内不能含空白，Bash 编码必须是 Python 可识别的文本编码。项目文件顶层同名键不读取；Bash 路径与编码只能由用户设置或环境变量提供，项目设置不能改写。

新会话的工作区由 `--workspace`、`AGENT_WORKSPACE` 或启动目录依次确定，显式 `--workspace .` 选择启动目录。恢复和打开已有会话时按已保存的工作区选取项目设置，chat 的 `/open` 随会话切换，`/new` 回到启动时指定的默认工作区。选择另一个工作区时继续使用启动时的 `.env` 及其来源记录，当前进程中显式设置的值优先。相对的工作区和会话目录仍按启动目录解析，`runtime` 没有路径键。仅查看、管理或导入导出本地会话的命令沿用已有目录设置。

`approval` 查看和取消仅加载会话目录及用于核对审批的 Bash 启动配置。Bash 路径先取 `AGENT_BASH_PATH`，缺失时使用用户设置的 `bashPath`，损坏的用户设置会被忽略以保证取消可用。使用独立的 `approval` 命令批准或拒绝后，原轮默认不限步数。在 chat 内处理审批时，继续使用当前 chat 启动时指定的 `--max-steps`。

项目设置默认跳过，包括非交互运行。需要使用这些设置时，可以临时允许当前项目，也可以记住决定：

```powershell
uv run li-agent run "检查项目" --workspace D:/work/demo --trust-project
uv run li-agent trust-project --workspace D:/work/demo --allow
uv run li-agent trust-project --workspace D:/work/demo --deny
```

`--no-trust-project` 可以临时跳过已授权的项目设置及 Skills。`run`、`resume`、`chat`、`compact`、`fork --summary` 和审批后继续都支持单次决定。使用 `chat --trust-project --session ID` 时授权的是该会话绑定的项目。现有终端会话重新打开工作区或重启后可读取新保存的设置。只想允许项目 Skills 时可继续使用 `--trust-project-skills`。项目授权不批准 Bash 命令。文件范围与两种信任的优先级见[项目资源信任契约](../spec/context.md#项目资源信任)。

缺少可加载的文件或缺少键时回退到较低层。JSON 语法及结构错误、`runtime` 中的未知键会报错。只有最终选中的值会检查类型和范围，所选值无效时停止启动并指出来源与键，组合预算错误列出三个来源。提示省略设置值。

<a id="harness-profile"></a>

### 启动组合

没有用户 `profiles.toml` 时可以直接用 `li-agent --profile reader services` 查看随包提供的只读组合。已有用户文件时以用户文件为准，省略 `bundles` 的旧配置保持兼容。

同一台机器可以保留多套配置。例如，把下面的内容写入用户目录下的 `~/.coding-agent/profiles.toml`，就能按需打开只读、临时的终端会话。

```toml
[profile.reader]
bundles = ["base", "reader"]
entry = "builtin.entry.chat"
loop = "builtin.loop.serial"
session_store = "builtin.session.memory"
preset = "minimal"

[profile.review]
entry = "builtin.entry.fullscreen"
preset = "review"
```

```powershell
uv run li-agent --profile reader services
uv run li-agent --profile reader run "请读取 README.md，说明如何启动"
uv run li-agent --profile review
```

`--profile` 写在子命令前。`services` 离线列出各服务及默认预设，无需 API 密钥。示例中 `reader` 仅开放 `read`，退出后不保留可重开的磁盘会话。`review` 省略命令时打开全屏 Chat。显式指定 `run`、`chat` 或 `rpc` 会使用指定入口。`builtin.entry.rpc` 只使用标准输入输出，不监听端口。

想让服务选择成为默认值，可在用户 `~/.coding-agent/settings.json` 中设置 `"harnessProfile": "reader"`。直接运行 `li-agent` 仍要求交互终端，只有显式的 `--profile 名称` 才根据 `entry` 改变默认启动入口。项目设置和 `.env` 不能指定启动组合。显式 `--preset` 优先于组合中的默认预设，原会话的预设绑定和宿主权限限制继续生效。

如果启动组合不可用，用 `li-agent --profile 名称 services` 核对拼写和协议。修复前仍可用 `li-agent history 会话ID` 查看已有磁盘历史。使用内存组合时不能通过创建同名新会话找回历史。各键的默认值和 Python 嵌入方式见[服务接口](../spec/harness-services.md)。

### Agent 预设与插件

`uv run li-agent chat --preset minimal` 只提供读取工具。默认 `coding` 由宿主选择工具，`review` 只读，搜索还要求宿主启用。SDK 可用 `AgentSession(config, preset="review")`。已有会话恢复绑定的组合。必需插件缺失、版本或授权变化时，先恢复原组合或新建会话，未决操作不会自动重放。

自定义预设放在用户目录或受信项目的 `.coding-agent/presets/<名称>.toml`。内置名保留，同名自定义项优先选择受信项目文件。下面的 `inspect.toml` 可通过 `--preset inspect` 选用。

```toml
role = "Inspect files and report evidence."
enabled_plugins = ["builtin.filesystem"]
allowed_tools = ["read"]
read_only = true
```

还可指定已配置的 `model`、`disabled_plugins` 和 `[plugin_config.demo]`。省略允许列表沿用宿主限制，空列表禁用全部；预设不能扩大宿主授权。项目资源信任与执行 Python 插件的授权分开。先审查代码，再由宿主按来源和 ID 授予声明过的能力。进程内插件没有沙箱。

- 用 `/prompt` 或 `/prompt sections` 查看提示段顺序和来源。`/prompt stats` 列出字符数、本地 Token 估值与工具 Schema。每条命令按当前配置独立检查，动态插件可能返回新值。检查发生在扩展变换之前，不能复原历史请求。
- `tool_policy` 随工具组合变化。看到 `notes_boundary` 表示当前没有托管笔记工具，模型被提示不要猜测其存储路径。这不会禁止读取用户指定的普通文件。
- `/prompt show` 在遮盖位置显示占位符，隐藏项目规则、笔记、自定义角色、技能目录和外部内容。工作区路径仍可见。仅在本地交互终端使用 `/prompt show raw` 并在独立提示中输入大写 `SHOW` 才能展开。其他输入或取消均不展示原文。已知凭据仍会过滤，注意终端回滚和屏幕共享。
- 用 `/presets`、`/plugins`、`/plugins info ID`、`/tools`、`/capabilities`、`/prompt sections` 检查实际组合。`/plugins doctor` 查看诊断，`/usage` 按模型汇总请求，缺失用量显示未知。
- 要调整已绑定会话的插件组合，先用 `/new` 新建会话。用 `/plugins disable ID` 临时停用，`/plugins enable ID` 只能恢复本次停用且仍获允许的插件。`/plugins reload` 在空闲时重载。
- 例如输入 `/plugins disable builtin.review` 后，`/review` 会从帮助和补全中消失，手动输入也不会生成草稿。停用插件不会把命令名让给外部扩展，也不会解除已有只读限制。
- `/plan on` 进入只读规划，`/plan off` 恢复预设限制，宿主强制规划仍有效。在新 Coding 会话输入 `/review 范围`，核对草稿后发送。按需在允许列表包含 `builtin.todo`，模型可维护当前会话清单，`/todo` 查看进度。
- 记忆默认关闭。显式选择 `builtin.memory` 后，还需在用户 `~/.coding-agent/settings.json` 中配置 `{"memoryProjects":{"/项目绝对根路径":true}}` 或由宿主授权。每项目最多 32 条，每条最多 500 字，最近 5 条可进入模型提示。只保存允许发给模型的内容，勿记录凭据。撤权停止访问，删除笔记需在授权有效时执行。

<a id="mcp-plugin"></a>

### 本地 MCP 服务

使用 `uv sync --inexact --extra mcp` 安装可选依赖。在项目根目录可用 `uv run --no-sync python -c "import sys; print(sys.executable)"` 查看解释器路径。仓库附带[示例服务](../../scripts/mcp_demo.py)，只查询固定的演示数据。

把以下内容合并到用户目录的 `~/.coding-agent/settings.json`。把项目根路径、解释器和示例脚本替换为本机绝对路径。Windows 可使用正斜线，解释器通常位于 `.venv/Scripts/python.exe`。

```json
{
  "mcpProjects": {
    "/absolute/project": {
      "enabled": true,
      "servers": {
        "demo": {
          "enabled": true,
          "type": "stdio",
          "command": "/absolute/Li-Agent/.venv/bin/python",
          "args": ["-I", "/absolute/Li-Agent/scripts/mcp_demo.py"],
          "allowed_tools": ["lookup"]
        }
      }
    }
  }
}
```

1. 在已授权工作区用 `uv run --no-sync li-agent chat` 新建对话。输入 `/mcp` 核对授权，此命令不会启动服务。
2. 输入 `/mcp tools`。看到 `mcp__demo__lookup` 表示成功发现工具。该检查结束后会关闭进程，无须调用模型。
3. 发送“使用 demo 服务查询第 12 号工单”。如果模型选择该工具，请在面板核对服务 `demo`、工具 `lookup` 和参数 `{"number": 12}`，选择「允许（仅本次）」后查看结果。示例工单描述设置页未记住主题。
4. 将服务的 `enabled` 改为 `false` 即可停用。插件组合变化时需新建会话。详见[配置限制与故障处理](../spec/mcp.md)。

**只授权可信程序。** 发现工具就会启动服务并运行其代码。`allowed_tools` 限定候选工具，每次调用都需[单独批准](#51-人工审批与安全继续)。`--approval-policy never` 会拒绝调用，包含 full-access 模式。只读、Plan、工作区写入限制和子任务下不会启动服务。程序有当前系统用户的访问能力，不受 Web 域名限制。参数展示会遮盖常见凭据，但原始请求会进入本地会话，请勿传入密钥。

<a id="web-plugins"></a>

### 网页抓取、搜索与浏览器

三个插件默认关闭，按需选用。已知网址用 `web_fetch`，找资料用 `web_search`，需要点击或检查渲染效果时用 `browser`。只用浏览器可仅装 `browser`，抓取和搜索共用 `web`，提取 PDF 文字另加 `pdf`。同时使用的安装命令如下。

```sh
uv sync --extra web --extra browser --extra pdf
uv run --no-sync python -m playwright install chromium
```

将以下配置合入用户目录的 `~/.coding-agent/settings.json`，把项目路径替换为实际绝对根路径。Windows 路径按 JSON 规则转义反斜线。仅保留要启用的条目。项目内的同名设置不会授权联网。

```json
{
  "webProjects": {
    "/work/demo": {
      "builtin.web_fetch": {
        "enabled": true,
        "domains": ["docs.python.org"],
        "local_origins": ["http://127.0.0.1:5173"]
      },
      "builtin.web_search": {
        "enabled": true,
        "provider": "duckduckgo",
        "domains": ["html.duckduckgo.com"]
      },
      "builtin.browser": {
        "enabled": true,
        "headless": true,
        "local_origins": ["http://127.0.0.1:5173"]
      }
    }
  }
}
```

1. 在项目内用 `uv run --no-sync li-agent chat` 新建会话。用 `/plugins info builtin.browser` 和 `/tools` 检查开放项。临时停用用 `/plugins disable builtin.browser`，恢复用 `/plugins enable builtin.browser`。永久关闭可删掉对应条目或改为 `"enabled": false`。组合变更请先 `/new`。
2. 抓取示例为“读取 http://127.0.0.1:5173/ ，列出一级标题和链接”。搜索示例为“搜索 Python asyncio timeout 和 TaskGroup，列出来源网址”。搜索结果中的网站需要单独授予抓取或浏览器访问权。
3. 本地站点运行后，可输入“打开 http://127.0.0.1:5173/ ，读取可访问性快照，点击帮助，核对标题并截图”。图片模型能接收截图，文本模型可改看快照。建议把交互步骤放在同一次请求中。追问会开启新轮次，需重开页面并获取新引用。
4. 子请求也要授权。页面异常时先让 Agent 查看 `network` 和 `console`，只补充需要的来源。不要授权保存个人数据、管理服务或密钥的端口。GET 也可能触发站点操作。输入、页面结果和截图可能写入会话并发送给模型。
5. DuckDuckGo 无需用户密钥，遇到限流或验证请稍后重试。使用 Tavily 或 DeepSeek 时，将 provider 分别设为 `tavily` 或 `deepseek`，域名改为 `api.tavily.com` 或 `api.deepseek.com`，在进程环境中设置独立的 `LI_AGENT_TAVILY_SEARCH_KEY` 或 `LI_AGENT_DEEPSEEK_SEARCH_KEY`。请求可能计费，缺失凭据时不发送，不自动使用模型密钥。
6. 跨源跳转还需在对应工具配置里列出 `redirect_origins`。浏览器表单目标用 `form_urls` 逐个列出同源完整地址，如 `["http://127.0.0.1:5173/save"]`。允许 POST 还需 `allow_post` 为 true。只在指定 `cookie_origin` 时转发对应来源的 HTTP Cookie。不要用这些选项授权真实账号或支付操作。见[网页工具契约](../spec/web.md)。
7. 仅对自建的临时 Chromium 测试实例使用 Attach。将其完整回环 CDP WebSocket 地址写入该项目的 `builtin.browser.attach_ws`，再显式调用 `attach`。它只操作新建的隔离上下文，不接管已有标签。不要使用个人浏览器或对外公开调试端口。

SDK 可直接传 `Config(..., plugin_config={"builtin.web_fetch": {"enabled": True, "domains": ["docs.python.org"]}})`。完整参数、预算、权限范围与限制见[网页工具契约](../spec/web.md)。

### 可执行项目扩展

项目根内 `.coding-agent/extensions/extension.py` 可提供同步 `register(registry)` 函数，用既有工具注册表注册自定义工具，也可注册事件 hook、chat 命令和主任务请求视图变换。默认不加载，也不受项目运行设置、Skills、静态资源包或项目自身配置授权；扩展是用户显式授信的本地 Python 代码，在宿主进程内运行，不提供沙箱。

```python
from agent_core.tools import Tool, ToolResult

def on_tool_end(event):
    # 只读通知；异常会被隔离并停用该 hook
    pass

def hello(context):
    return f"你好，{context.args or '世界'}"

def add_reminder(messages):
    # 只改发送视图副本，不写回会话历史
    return [*messages, {"role": "user", "content": "请先核对工作区"}]

def register(registry):
    registry.register(Tool(
        name="extension_echo", description="回显",
        parameters={"type": "object", "properties": {}},
        execute=lambda **kwargs: ToolResult(ok=True, content="ok"),
    ))
    registry.on_event("tool_end", on_tool_end)
    registry.register_command("hello", "示例命令", hello)
    registry.register_context_transform(add_reminder)
```

扩展命令会出现在 `/help` 和命令补全中，输入 `/hello 参数` 执行；命令名须小写，不能覆盖内建命令。修改入口后，在 chat 空闲时输入 `/reload`。内容未变时沿用当前实例；通过注册和激活的新版本会替换旧版本，命令和后续轮次一起切换，旧实例执行清理。重载失败时显示原因并保留当前项目上一份可用实例。

```powershell
# 仅本次允许，run/resume/rpc/chat 均支持；拒绝用 --no-trust-project-extensions
uv run li-agent run "检查项目" --workspace D:/work/demo --trust-project-extensions
# 持久化到用户设置；拒绝用 --deny
uv run li-agent trust-extensions --workspace D:/work/demo --allow
```

入口必须是项目根内的普通文件，基础工具始终可用；工具重名只跳过该工具。撤销持久授权后，下一次 `/reload` 或其他空闲输入会卸载扩展；当前项目的单次授权优先。切换到其他项目根会清理旧实例，并按目标项目授权加载。入口删除或越界时也会卸载。事件 hook、命令或请求视图变换失败会被隔离：hook 停用自身，变换回退到上一份有效视图，运行继续。请求视图变换只影响主任务发送给模型的内容，不写回会话历史，也不改变预算、工具配对、持久化或恢复语义。扩展工具仍遵循原有工具规则，Bash 仍需要单独审批。`/reload` 刷新入口代码，入口所导入的其他模块仍遵循 Python 导入缓存。

### 终端主题、快捷键与展示

用户与可信项目设置文件还接受 `ui` 子节，用于终端主题、快捷键和展示定制。项目 `ui` 与项目 `runtime` 一样默认跳过，只有项目资源获得信任时才读取；`ui` 与 `runtime` 互不影响。例如：

```json
{
  "ui": {
    "theme": {"preset": "light", "codeTheme": "monokai"},
    "keybindings": {"toggleTool": ["f2"]},
    "display": {"toolPreviewLines": 8, "showReasoning": false}
  }
}
```

| 文件键 | 取值 | 说明 |
| --- | --- | --- |
| `ui.theme` | 预设名 `default`、`light`、`mono`，或含 `preset` 的对象 | 对象可在预设上覆盖 `userStyle`、`reasoningStyle`、`codeTheme`、`toolStyle`、`toolStyleOk`、`toolStyleError` |
| `ui.keybindings` | 动作名到按键字符串或非空字符串数组 | 动作名包括 `toggleTool`、`historyView`、`reviewDiff`、`scrollUp`、`scrollDown`、`submit`、`complete`、`dismiss`、`newline`、`interrupt` 和 `externalEditor` |
| `ui.display.toolPreviewLines` | 大于等于 1 的整数 | 工具结果折叠行数，默认 12 |
| `ui.display.showReasoning` | JSON 布尔值 | 是否展示 reasoning，默认 `true` |

默认主题与默认快捷键保持历史行为。未知主题、未知动作、无效按键或类型错误不会中断启动：对应项回退默认并给出诊断；设置文件本身无法解析时保留上一份可用配置，修正后可再次 `/reload` 恢复。两个动作配置到同一按键（含 `tab`/`c-i`、`enter`/`c-m` 等别名）会被检测为冲突：引入覆盖的一方回退该动作默认序列并给出诊断，不会静默互相覆盖。修改后在 chat 空闲时输入 `/reload` 生效，重载会重建实际输入区绑定并保留草稿、历史与默认动作，连续重载不叠加；运行中的轮次不受影响。UI 设置按当前会话绑定的工作区解析，切换 `/new`、`/open`、`/fork`、`/import` 后跟随实际会话。契约见 [UI 定制契约](../spec/ui.md)。

## 4. 日常对话与运行控制

### 4.1 输入和停止

| 操作 | 行为 |
| --- | --- |
| Enter | 有补全菜单时确认选中项（未选中时取首项）；菜单关闭后提交当前输入 |
| Ctrl+J | 在输入区换行 |
| Ctrl+X Ctrl+E | 用外部编辑器编辑当前输入；保存并退出编辑器后回到同一输入区，不会直接提交 |
| 上/下键 | 菜单打开时选择候选；否则沿用输入历史和多行光标操作 |
| Tab | 填入当前候选；无菜单时请求补全 |
| Esc | 关闭补全菜单，保留原输入 |
| 空闲时 Ctrl+C | 清除当前输入 |
| 运行时 Ctrl+C | 停止当前任务，等待模型流、子进程和写入清理后返回输入 |
| `/exit` | 退出；运行中输入时会停止当前任务后退出 |

连续 Ctrl+C 不会跳过清理过程。一次中止后是否可继续原会话，取决于保存状态；参见 [停止状态与排障](#10-停止状态与排障)。

输入 `/` 自动列出现有命令及说明，`/mo` 等前缀筛选。仅单行命令名且光标在末尾时触发命令补全，运行中只列 `/steer`、`/follow`、`/pending`、`/subagents`、`/exit`。精确命令名不重复提供自身候选。

在 chat 消息里输入独立的 `@` 和路径前缀可补全当前工作区路径。选中目录后可以继续补全下一段，选中文件后回到输入区继续编辑。相对路径、中文和多条引用可以混用，例如 `比较 @src/config.py 和 @"文档/部署 说明.txt"`。带空格和无扩展名的裸文件名用双引号，例如 `@"README"`。未加引号的路径写到空白为止，路径中需包含点号、目录分隔符或盘符前缀。邮箱、普通 `@` 和独立 `@同事` 保持原文。若路径形状的普通文本需要避免解析，可以写 `@@`，两个字符都会保留。

提交时读取工作区内的普通 UTF-8 文本文件（允许 BOM），同一真实路径每条消息只读一次。正文与每个文件的标记合计上限为 50 KiB，并计入现有上下文预算。路径须相对于当前会话的工作区，指向区外的链接会被拒绝。引用缺失、无法读取、格式无效或超限时会提示原因并保留原输入。引用可以与显式技能、运行中的方向调整和后续任务一起使用，排队消息在实际消费时才读取，失败项可用 `/take` 取回修正。

正文快照进入本轮模型请求，并随该条消息保存在会话和 JSONL 导出中。输入历史、消息历史和 HTML 导出显示原输入。恢复会话沿用保存的快照，历史消息分支取回原输入供编辑，显式重新提交时才按当时的磁盘内容读取。引用入口用于 chat 的工作区文本。

#### 外部编辑器、图片与 shell 快捷入口

- **外部编辑器**：空闲或运行中按 Ctrl+X Ctrl+E，把当前输入区文本交给 `$VISUAL`、`$EDITOR`，Windows 未设置时回退 `notepad`。保存并退出编辑器后，文本回到同一输入区，仍需按 Enter 才提交；编辑器非零退出或启动失败时保留原输入并提示。VS Code 等不阻塞的编辑器请使用 `code --wait` 一类参数，确保返回前已保存。
- **图片附加**：`/image <路径>` 附加一张图片，可重复，最多 10 张；`/image` 查看待发送图片，`/image clear` 清空。`/paste-image` 从 Windows 剪贴板读取图片；其他平台明确提示仅支持 Windows，不伪造能力。图片复用 `run --image` 的解析、单张 5 MiB、10 张、PNG/JPEG/GIF/WebP、图片模型白名单、输入预算和会话保存保护。当前模型未在白名单时拒绝附加，不请求模型；附加状态与正文草稿独立，失败、中断或取消不会丢掉已输入的正文或已附加图片。
- **`!` / `!!` shell**：仅在空闲时、整条消息以标记开头才执行。`! 命令` 在会话工作区运行，使用与 Bash 工具相同的受控 Shell、安全规则和输出截断；成功或失败的有界输出加入下一次普通消息的模型上下文。`!! 命令` 只在本终端显示，不进入会话或模型上下文。快捷命令不生成审批请求，DENY 始终拒绝，ASK 仅在有效的 full-access + never 且无项目限定时执行；运行中、模板展开、模型输出和排队正文都不会自动触发。`!` 输出里的 `@` 不作为文件引用解析。下一条消息若是 `/skill:`、`/prompt:` 或其他命令，待加入的输出会保留到之后的普通消息。

支持 ANSI 的终端中，正文实际渲染 Markdown：标题、强调、段落、列表、引用、表格、链接与高亮代码块。接口实际返回的 thinking 使用独立弱化斜体区域。chat 的消息区流式更新，与输入/菜单/底栏共用刷新。普通 chat 在轮次正常完成后立即把完整记录写入终端滚动历史。PageUp/PageDown 可浏览运行中的消息区。工具采用独立背景块，运行中、完成、失败同时用背景和文字说明状态。终端控制码转为可见转义。`run/resume --no-stream` 在终端渲染最终 Markdown；重定向输出保留文本，NO_COLOR 保留无色显示，非 ANSI 环境沿文本回退。未完成输出仍有提示；显示样式不修改会话保存的 Markdown 源文。

工具卡片按“名称/参数 → 返回 → 状态/耗时”展示，开始与结束更新同一张卡片。运行中、全屏 chat 和 F7 交互历史中，可双击指定卡片的标题，原位展开该次调用的参数与已保留的输出。再次双击同一标题收起，多张卡片可各自展开。鼠标滚轮和 PageUp/PageDown 可浏览长结果。Ctrl+O 仍可切换最近工具。

普通 chat 完成一轮后，工具卡片和答复一起写入终端滚动历史。按 F7 打开交互历史，可双击本轮、早前轮次或重开会话后恢复的工具卡片，也可按 Ctrl+O 定位并切换最近的工具。再次按 F7 或按 Esc 返回输入区并保留草稿。终端滚动历史中的卡片会提示从 F7 打开交互历史。

卡片默认折叠。折叠时按终端列宽显示摘要，普通结果默认显示前 8 和后 4 个显示行，Bash 实时输出显示尾部 5 行。`--verbose-tools` 可在各入口默认展开参数与返回。工具自身截断仍存在。

同一次模型响应中相邻的 `read` 和 `ls` 可以同时执行，每组最多四个。工具块按实际完成先后更新，会话历史仍按原请求顺序保存。文件修改、Bash 和其他工具会依次执行。遇到待审批的调用时，其后的调用跳过。执行中取消且结果未保存时，按会话的未决工具提示核对，避免重复执行。

#### 审阅编辑 Diff

成功的 `edit` 会显示一张默认折叠的卡片，标题包含文件路径和增删行数。每张卡片对应一次实际写入。连续编辑同一个文件时，可分别查阅各次改动。两列行号依次来自修改前和修改后，`-` 标出删除内容，`+` 标出新增内容。

| 按键 | 操作 |
| --- | --- |
| F4 | 聚焦当前聊天中最近的编辑卡片 |
| Tab / Shift+Tab | 切换到下一张或上一张卡片 |
| Enter | 展开或收起当前卡片 |
| ↑ / ↓、PageUp / PageDown | 逐行滚动或翻页，标题和可见行范围留在卡片内 |
| ← / → | 横向浏览长代码行，行号保持可见 |
| Esc | 返回消息输入框并保留草稿 |

保持会话打开时，可以回看已滚入终端历史的编辑。持久化会话记录保存工具结果的文本摘要。

#### 全屏聊天与侧栏

运行 `uv run li-agent chat --full-screen`。80 列起可同时显示对话和侧栏，可用鼠标拖动中间的分隔线。窄屏时用 F2 在对话和侧栏间切换，放宽窗口后恢复之前的分栏宽度。使用 `--session <ID>` 打开已保存的对话，工具时间线也会加载该会话已有的工具记录。

| 操作 | 行为 |
| --- | --- |
| F2 或点击顶部侧栏按钮 | 打开或收起侧栏 |
| F6 或点击区域 | 在输入框、对话历史和可见侧栏之间切换焦点 |
| ↑ / ↓、PageUp / PageDown、鼠标滚轮 | 滚动相应的历史或侧栏，保留另一栏的位置 |
| ← / → 或点击侧栏标签 | 切换「会话信息」和「工具时间线」 |
| F3 或点击「上下文估算」 | 打开最近主请求的上下文构成，再按 F3 或点击「返回」回到原标签和滚动位置 |
| Esc | 从上下文明细返回标签，或从浏览区域回到输入框 |

侧栏底部显示最近主请求的缓存命中率、输入估算和有效预算。缓存命中率使用接口报告的缓存读取量除以输入量，缺失时显示「—」。分类占用基于此次实际发送内容估算，合计与该请求的输入估算一致。旧会话缺少明细时会明确提示。

### 4.2 调整方向和排队任务

运行中输入普通文字，或输入 `/steer 消息`，会把要求加入方向调整队列。它在安全边界进入当前轮次，不打断已请求的工具批次，也不重置该轮步数预算。

`/follow 消息` 把要求排到当前工作正常结束之后，作为新一轮任务处理。例如：

```text
/steer 暂时只修改解析函数，不要更改公开接口。
/follow 完成后补充空输入与中文输入的测试。
```

用 `/pending` 查看队列，`/take steer` 或 `/take follow` 将一条消息取回输入区，`/clear-queue` 清空尚未消费的消息。切换或新建会话前，需要先取回或清空队列。中止不会静默丢掉未消费输入。

队列和尚未提交的输入区修改属于当前进程；退出前请自行保存需要保留的内容，不应把它们当作跨进程持久化的会话消息。

### 4.3 子 Agent 委派

普通和全屏 `chat` 中，可以直接提出委派要求，例如「让子 Agent 只读核对 README 的启动步骤，然后根据核对结果更新使用说明」。模型调用委派工具时一次委派一项，用户也可[并行运行只读任务](#并行运行只读任务)。子 Agent 共用工作区，默认使用当前模型，在独立会话中执行。新子会话从委派说明开始。追问时保留自己的对话、工具结果和摘要，受上下文预算限制。它不会自动获得主会话历史。子任务最多使用父轮已开放的内置文件、搜索和 Bash 工具，权限最高为 default。不会借入父扩展，也不提供记忆、待办、Web、MCP 或再次委派的工具。会话中保存原工具和预算上限，重开后仍受当前宿主限制。没有原上限记录的旧委派会话按只读处理。普通 Bash 仍具备系统用户权限，工具列表限制无法阻止命令自行访问网络或文件。主 Agent 收到子任务的最终正文或失败原因后继续处理原任务。

`delegate_task` 工具卡片显示任务说明、模型、子会话和执行状态。用 `/tree` 查看会话关联。子任务需要人工审批时，当前聊天显示子会话 ID、实际工作目录和命令。按 ↑/↓ 选择一次允许或拒绝，Enter 确认，Esc 拒绝。委派限时 180 秒，包含等待审批的时间。按 Ctrl+C 停止当前任务时，聊天同时停止子任务并等待清理。已进入工具执行但结果未确认时，仍按未决工具规则处理。

**选择角色和模型**

默认开启自动委派。主 Agent 能根据任务选择是否委派及选择哪个角色。用自然语言说明角色、模型和任务时，主模型负责理解要求。要直接指定角色并保证使用所选模型，可以在空闲时输入 `/subagents start 角色 [--model 模型名称] 任务`。该命令直接发给子模型，绕过父模型改写，仍经过权限、插件、审批、预算和日志检查。首次在空白 Chat 中使用会建立本地父会话。

```text
/subagents roles
/subagents role review
/subagents models
/subagents auto off
/subagents start review 只检查登录模块的异常处理，按文件和行号列出问题。
/subagents auto on
```

用 `/subagents auto` 查询开关。关闭时主模型拿不到委派工具，手动新建、追问和补交仍可用。开关调整仅对本次 Chat 进程生效。用 `/subagents show ID` 查看某个子会话的详情，也可使用原命令 `/subagents ID`。

| 角色 | 任务 | 可用能力上限 |
| --- | --- | --- |
| `explore` | 查找代码、梳理依赖和调用路径 | 只读 |
| `plan` | 拆解步骤、识别风险、设计验证方法 | 只读 |
| `review` | 检查缺陷和回归，给出文件与行号 | 只读 |
| `coding` | 实现改动并核验 | 按父级授权读写、执行 |
| `test` | 编写、运行测试并报告遗漏 | 按父级授权读写、执行 |

**自定义角色**

用户文件 `~/.coding-agent/presets/inspect.toml` 或受信项目的 `.coding-agent/presets/inspect.toml` 可定义角色。自定义同名文件优先用受信项目版本。五个内置名称只接受用户文件定制，例如 `~/.coding-agent/presets/review.toml` 可以只写默认模型和预算，不能解除只读。子角色和启动参数 `--preset` 使用不同的字段校验，下面含子任务预算的样例仅用于委派。

```toml
role = "检查错误处理分支，列出可复现的问题和对应行号。"
read_only = true
allowed_tools = ["read", "grep", "find", "ls"]
max_model_requests = 6
max_tool_calls = 12
# model = "@compat/your-model"
# reasoning_effort = "high"
```

保存后可用 `/subagents start inspect 检查 src/ 下的错误处理`。搜索工具需父级已开放。角色允许列表与父级能力取交集，空列表不提供工具。两项预算均为正整数，按子会话跨轮累计，同时消耗[父子共享额度](#调用限额与安全记录)。未设的项只有父级限制。

模型按本次指定、角色默认、父会话当前模型的顺序选择。可从 `/subagents models` 复制完整名称，例如 `/subagents start review --model @compat/your-model 核对错误分支`。指定模型不可用时会报错。推理强度省略时沿用所选模型设置，已知不支持的档位会被拒绝，未知档位由服务端决定。

**授权与恢复**

以下为 `~/.coding-agent/settings.json` 的可选顶层设置，示例模型需替换成[已经配置的模型](#多服务商配置和历史确认)。项目不能自行授予跨服务商权限。

```json
{
  "autoDelegate": true,
  "disabledSubagentRoles": [],
  "subagentModels": ["your-current-model", "@compat/your-model"]
}
```

省略 `subagentModels` 时仅允许父会话同一端点的目录模型。填写后，只允许列表中的模型，包括需要继续使用的父模型。跨服务商时，目标端点可能收到任务描述、工作区规则、工具结果及代码。子任务结果会进入父会话，请只授权可信服务商。设置变更后重新启动 Chat。角色文件在新建和接续时重新读取。

指定角色或模型的子会话固定使用创建时的角色定义、模型、端点和推理强度。父级在同一端点切换模型后仍可继续原子会话。角色失效、授权撤回、角色定义变化或父级跨端点时会阻止原委派接续。要换角色或模型，请新建子会话。未指定角色和模型的旧式委派保留原有同模型接续约束。

**给同一个子 Agent 发消息**　例如，先让主 Agent「委派一个子 Agent 只读检查登录逻辑，列出可能遗漏的测试」。在父会话输入 `/subagents`，复制显示「可续聊」的完整子会话 ID。把下列命令里的 `ID` 换成这串 32 位标识。

```text
/subagents send ID 按你之前列的清单重新检查，只列仍未覆盖的测试。
/subagents turn ID 1
/subagents ID
```

第一条直接向原子会话发起下一轮，只请求子模型，结果也保存在父会话。后两条分别查看第一轮和最新一轮。也可以告诉主 Agent「请继续委派给子会话 ID，让它按原清单复查，并帮我汇总变化」，由主模型选择工具。

| 使用时机 | 在父会话输入 | 效果 |
| --- | --- | --- |
| 父任务正常完成后 | `/subagents send ID 消息` | 立即开始下一轮。不会自动新建其他子会话 |
| 指定子任务执行中 | `/subagents steer ID 消息` | 在下一次安全边界调整方向。无法撤销已执行的操作 |
| 指定子任务执行中 | `/subagents follow ID 消息` | 等父任务正常结束再追问。仅在当前聊天排队，退出后丢失。目标已换轮或无法继续时不发送 |

`/subagents` 还列出角色、模型及来源、推理强度、轮数、状态、耗时、停止原因、交付状态和未决工具。只有当前聊天持有的活动任务会显示运行中或等待审批。重开后没有可靠终态的任务显示状态无法确认。

- `/subagents 子会话ID` 查看最近一轮的脱敏正文、文件变更、检查、证据节点和未解决项。`/subagents turn 子会话ID 轮次 [页码]` 查看历史，轮次从 1 开始。缺少证据时显示未知。长正文每页 1600 个字符，例如 `/subagents 子会话ID 2`。
- `/subagents stop 子会话ID` 只停当前聊天的指定子任务，主任务接收停止结果后继续。审批面板打开时按 Ctrl+X 达到同样效果。停止不会撤销已有文件修改。
- 退出后用 `uv run li-agent chat --session 父会话ID` 重开原父会话，再用 `/subagents` 选择目标。临时会话不能跨进程接续。直接用 `/open` 打开子会话并独立发送新消息后，该会话与原委派的绑定解除，父会话仍可查看已交付的结果。
- 「可续聊」表示历史记录满足条件，发送时仍要核对权限、模型、工作区、预算和占用。上一轮已取消、失败、未决或被插件屏蔽时不能续聊。如果子会话中断、没有终态也没有未决工具，先核实状态，再按普通恢复规则显式运行 `uv run li-agent resume 子会话ID`。恢复会请求模型。
- 子会话原轮成功且父会话仍未收到结果时，在父会话用 `/subagents deliver 子会话ID` 补交。主模型发起的委派用 `/resume` 继续父任务。手动追问补交成功后可直接继续发消息。补交本身不请求模型，也不执行原工具。混合工具批次、未决子工具、已取消的委派、缺少原调用关联的旧日志都不能补交。已交付的结果不会重复追加。

#### 并行运行只读任务

任务组需要同时启用 `builtin.agents` 和 `builtin.subagent`。只想保留单项委派时，可在新会话输入 `/plugins disable builtin.agents`。停用后无法启动或补交任务组，仍可查看已有组，并在原前台停止运行中的组。停用 `builtin.subagent` 会同时关闭单项委派和任务组的执行入口。

在空闲的普通或全屏 Chat 输入以下单行命令，按项目实际文件名修改任务。每个成员有独立的子会话。宿主会先检查整组角色和权限，同时运行的成员最多两个，还受共用预算与并发上限限制。

```text
/subagents group start [{"item_id":"map","role":"explore","task":"在 entry.py 定位调用点"},{"item_id":"risk","role":"review","task":"审查 calc.py 的除零风险"}]
/subagents group
/subagents group show 组ID
/subagents group stop 组ID risk
/subagents group stop 组ID
```

用列表中的实际标识替换“组ID”。带成员名的停止只影响该成员。任务组按声明顺序交付，失败项不会被当作成功。父级需要委派权限，组成员只能使用获准的只读工具，不会继承父级项目记忆或知识库。此入口不支持后台运行、写入和审批。

退出后重开原父会话，先用 `/subagents group show 组ID` 核对状态。所有成员的原始结果可验证而父会话未交付时，可尝试 `/subagents group deliver 组ID`。证据不足时显示 `blocked`，请人工核对，不会自动重跑。

### 4.4 项目记忆

默认可以输入 `/memory` 查看用法。即使尚未授权，输入 `/plugins disable builtin.memory` 也会隐藏该命令。用 `/plugins enable builtin.memory` 恢复本次停用的入口时，原有授权范围保持不变。

先按[插件设置](#agent-预设与插件)启用 `builtin.memory` 并授权项目，在持久 Chat 完成一轮普通对话或打开已有会话。临时会话、子会话、规划模式、只读和仅工作区写入模式不能管理长期记忆。

```text
/memory propose 以后统一使用 uv run pytest
/memory confirm 确认码
/memory recall pytest
/memory list
/memory forget-id 笔记ID
/memory reject
```

新增、合并和遗忘先展示差异，5 分钟内使用实际确认码才会写入。发现相近条目时用 `/memory confirm 确认码 keep` 保留两条，或用 `/memory confirm 确认码 replace 笔记ID` 替换指定旧文。版本冲突后要重新预览。`/memory auto on` 只在当前会话为后续明确的单句约定生成本地候选，默认关闭，用 `/memory auto off` 关闭。模型的保存和遗忘请求也需要用户在前台操作。

旧列表在首次确认写入时升级，旧程序无法读取新格式。回退前请先在授权有效时核对并备份需要保留的原文。遗忘阻止笔记再次从记忆库注入，已发出的请求、旧会话和导出文件仍可能包含原文。详见[存储与迁移](../design/memory.md)。

### 4.5 项目知识库

知识库命令由 `builtin.knowledge` 提供。若预设使用 `enabled_plugins` 允许列表，需同时保留 `builtin.knowledge` 和提供文件读取的 `builtin.filesystem`。用 `/plugins info builtin.knowledge` 查看当前选择。停用知识库会隐藏 `/knowledge` 并阻止执行，磁盘上的索引仍保留。切换插件组合会清空当前临时 Chat 的内存索引，旧确认码也会失效。

在有文件读取权限的 Chat 中，指定工作区内的 UTF-8 Markdown 或纯文本文件，也可以预览一个目录。收录清单和发送给模型的材料分两次确认，确认码各自有效 5 分钟。

```text
/knowledge preview docs
/knowledge index 收录确认码
/knowledge search 发布回退
/knowledge ask 发布失败后先做什么
/knowledge send 发送确认码
```

`search` 在本地显示命中行。`ask` 先展示问题、片段和目标模型，请检查是否包含敏感内容。只有 `send` 才发送该问题和预览片段，不附带主对话历史或工具。回答下方的文件名与行号由本地核对。若在回答展示前原文发生变化或授权被撤销，本次回答和引用不会显示。已发出的请求无法撤回。

`/knowledge list` 查看来源，`/knowledge refresh` 只刷新已收录文件。新文件需重新预览。`/knowledge remove docs` 撤销目录中已收录的路径，`/knowledge clear` 预览清库，`/knowledge clear 确认码` 删除本项目索引和授权，保留源文件。`/knowledge cancel` 放弃待确认操作。普通 Chat 在用户目录保存索引，临时 Chat 只在内存中保存，切换会话或退出时清理。详见[限制和授权](../design/knowledge.md)。

## 5. 会话保存、打开与恢复

普通 run 和 chat 自动保存会话。可用名称标记用途，并按项目查找：

```powershell
uv run li-agent sessions --workspace D:/test/agent-playground
uv run li-agent show SESSION_ID
uv run li-agent diagnose SESSION_ID
uv run li-agent name SESSION_ID "修复配置解析"
uv run li-agent chat --session SESSION_ID
uv run li-agent chat --continue --workspace D:/test/agent-playground
```

`--continue` 打开指定工作区最近修改的会话；没有记录时进入新会话。如果最近会话未完成且不适合直接打开，会显示恢复提示，不会自动执行不确定的工具。

在 chat 中，`/new` 切到新会话，提交首条任务时才创建记录；`/open ID` 切换会话，`/open last` 打开当前工作区最近会话。`/name 名称` 修改当前会话名称。

**打开后追问**用于正常完成的会话，以及显式等待编辑或导航输入的分支。`resume` 从未完成任务保存的下一步接续。即使原轮曾达到步数上限，直接执行 `resume` 也会不限步数继续。

```powershell
uv run li-agent resume SESSION_ID
uv run li-agent resume SESSION_ID --max-steps 60
```

每用满 16 步，或显式上限还剩 3 次、1 次请求时，若末条是工具结果且预算允许，模型会收到交付提醒。本次运行成功使用 edit 或 write 后，下一次请求也会提醒核对最终文件、边界条件和未验证项，步数提醒优先。`done` 只表示模型结束答复。Bash 连续单调用即使参数变化，若退出状态和完整非空输出相同，默认第 5 次失败触发无进展保护。

若原轮已使用 40 步，`--max-steps 60` 还可执行 20 步。`diagnose` 显示停止原因、累计步数、本轮步数及保存的步数设置，不限步数显示为 `max_steps=unlimited`。`resume` 和 chat 中的 `/resume` 都拒绝直接续跑审批暂停、无进展或工具结果未确认的会话。

`model_length` 表示模型响应被截断。终端会显示当次请求的输出上限设置和恢复命令。用聊天内 `/resume` 或 `uv run li-agent resume SESSION_ID` 从最后一条完整消息或工具结果重新请求。截断片段不会加入完整历史，未完整生成的工具调用不会执行。接续会增加一个实际请求步，服务端仍可能截断本次响应。

临时会话只保存在当前进程内：

```powershell
uv run li-agent chat --temporary --workspace D:/test/agent-playground
```

临时会话中的文件工具仍真实操作工作区。退出前可以显式 `/export` 保存记录；退出后不能通过原内存会话 ID 找回它。

### 归档旧会话与清理归档

会话保留期由手动执行 `prune` 时指定。先用 `--dry-run` 查看候选和受保护的会话，再去掉该参数执行。下例只考虑指定工作区中最后修改时间早于 30 天且正常完成的会话，每次最多归档 20 个。省略 `--workspace` 时扫描所选存储目录的所有工作区，`--sessions-dir` 可指定存储目录。

```powershell
uv run li-agent prune --older-than 30 --workspace D:/test/agent-playground --limit 20 --dry-run
uv run li-agent prune --older-than 30 --workspace D:/test/agent-playground --limit 20
uv run li-agent sessions --archived --workspace D:/test/agent-playground
uv run li-agent restore SESSION_ID
```

归档会话可从 `sessions --archived` 查到。恢复后可用 `show` 或 `chat --session` 打开。恢复保留原修改时间，因此同一保留期可能再选中它。待审批、未决、待恢复及无法完整读取的会话保持原位。执行时若遇到活动锁或文件变化，命令会报告该项失败并继续尝试其他候选。

`prune --purge` 永久删除符合保留期的已归档日志。年龄仍按归档前的最后修改时间算，刚归档的旧会话也可能符合阈值。可用同样的选项先预览，例如 `uv run li-agent prune --older-than 90 --purge --limit 20 --dry-run`。这些命令仅处理本地存储，无需模型或 API key。详见[会话保留期与归档契约](../spec/runtime-events.md#会话保留期与归档)。

永久清理目前使用 Windows 的按句柄删除。无法确认文件身份、归档被占用或平台缺少按句柄删除能力时，该项会显示为跳过并保留文件。归档和恢复仍可用。

### 5.1 人工审批与安全继续

在交互式终端中，`run`、`resume`、`chat` 和 `approval` 批准或拒绝后继续的任务，遇到需要审批的 Bash 命令或本地 MCP 调用时都会原地显示审批面板。每条新请求都需要单独决定。面板列出命令与实际工作目录，或 MCP 服务、工具与脱敏参数。选项为「允许（仅本次）」「拒绝」。用 ↑/↓ 选择，按 Enter 确认。长命令可用 PageUp/PageDown 浏览。重新打开待审批会话也会显示面板。

- **允许（仅本次）**会执行当前请求，保存结果，再继续原任务。
- **拒绝**或按 **Esc** 会跳过请求，把拒绝结果交给模型继续处理。
- 请求或实际执行上下文变化后，旧决定失效。界面展示更新后的请求并等待重新选择。

- 在面板中按 **Ctrl+C** 或 **Ctrl+D** 退出并保留待审批请求。持久会话可用 `li-agent resume SESSION_ID` 重新打开面板。临时会话退出后即丢弃。
- 标准输入或输出重定向、终端不支持交互或使用 `--json` 时，任务遇到新审批请求会暂停并退出。交互式终端的 `--no-stream` 仍会询问。

独立终端入口如下，默认仅查看：

```powershell
uv run li-agent approval SESSION_ID
uv run li-agent approval SESSION_ID --decision approve --token TOKEN
uv run li-agent approval SESSION_ID --decision reject --token TOKEN
uv run li-agent approval SESSION_ID --decision cancel --token TOKEN
```

这些入口需要应用配置。查看和取消不调用模型，批准或拒绝后的任务继续会调用模型。CLI 决定的退出码及提示见[审批契约](../spec/approval.md#用户入口)。chat 可重新打开等待审批的会话后操作；有未决工具时仍拒绝打开执行。运行中的普通输入或模型回复不构成人工批准。

标识绑定会话状态、请求参数和工作区。Bash 还绑定实际执行环境，MCP 还核对服务配置、程序与绝对路径脚本的[文件身份](../spec/mcp.md#生命周期)和工具声明。批准须在请求生成后 15 分钟内完成。过期时请拒绝旧请求并重新发起，取消只保留原请求。请求或绑定变化、标识错误时操作会失败，应重新查看，不要复用其他会话的标识。DENY 命令不能批准。缺少结构化审批标记的旧日志不能自动审批。MCP 调用超时或传输中断时，请先核实外部操作，未决请求不能重放。

批准先保存执行前日志，再运行工具。执行中 Ctrl+C 会清理进程。中止、崩溃或保存失败后，结果尚未确认的工具按未决工具处理，禁止再次批准或用 `resume` 重放。结果完整落盘后，后续从下一次模型请求继续。审批工具动作不增加模型请求步数，继续时保留原轮起点。

审批期间的排队输入仍保留，可用 `/pending` 和 `/take` 取回再提交。本版本不会在审批命令返回后自动消费这些队列。

审批记录包含绑定校验。若 JSONL 导出脱敏改变了绑定内容，导入会拒绝不一致记录；不会静默重建批准。可以使用 HTML 查看脱敏记录。未经改变的历史审批可随已完成会话导入或分叉，但不能当作新请求的授权。

## 6. 历史导航与分支

分支用于从以前的对话位置尝试另一种方案。它保留原分支，创建独立会话；**不会恢复工作区文件，也不是 Git checkpoint**。新旧分支默认操作同一份项目文件。

先查看历史，再选择程序列出的编号：

```text
/history
/history --messages
/history --all
```

| 选择方式 | 示例 | 结果 |
| --- | --- | --- |
| 当前末尾 | `/fork` | 复制已完成会话，切到新分支 |
| 完成轮次末尾 | `/fork 1` | 保留该轮末尾的历史、摘要和计数 |
| 用户消息 | `/fork --message 4` | 取回该条原文，修改提交后才运行 |
| 安全消息节点 | `/fork --node 3` | 用户节点编辑原文；其他安全节点接收新的继续要求 |

消息及节点编号按完整历史位置计算，工具消息也占位置，不等于轮次编号。`--node`、`--message` 和轮次选择互斥。分叉要求源会话正常完成、工作区有效且锁可获取。

`/history --all` 标明节点是否可编辑、可继续或不可选。助手回复和完整工具批次结束点可继续；工具请求或批次中间结果不可单独选择，以免丢失结果配对。

中间节点分支显示为 `navigation`，等待你显式输入要求；不能通过 resume 自动启动。它沿用原轮剩余预算。正常完成的回复之后追加要求，则开启新轮预算。用户原文等待编辑的分支显示为 `fork_draft`；退出重开后取回保存的原文，尚未提交的编辑不会自动保存。

用 `/tree` 看分支关系和当前位置，再用 `/open NEW_ID` 切换。离线等价命令为：

```powershell
uv run li-agent history SESSION_ID --all
uv run li-agent fork SESSION_ID --node 3
uv run li-agent fork SESSION_ID --message 4
uv run li-agent fork SESSION_ID --turn 1
uv run li-agent tree --workspace D:/test/agent-playground
uv run li-agent chat --session NEW_ID
```

### 6.1 携带源分支摘要

如果希望带走原方案中的探索结论，显式添加 `--summary`：

```text
/fork --message 4 --summary
/fork --node 3 --summary
/fork 1 --summary
```

新分支先保留，再请求模型生成摘要。选择用户消息时，摘要从该原文开始；选择轮次末尾或非用户节点时，摘要从选定位置之后开始，直到分叉时的源历史末尾。它不重新复制共同历史。摘要作为带来源的历史数据进入上下文，不代表那些工具在当前分支重新执行过。

`/branch-summary` 查看成功摘要，或重试该分支尚未成功的摘要请求。成功后不会重复生成。失败或中止时，新分支及原文仍可打开；没有使用 `--summary` 创建的普通分支，不会因为查看此命令自动拥有新的摘要来源。

来源缺失或改变、请求或候选摘要超预算时会失败。已有成功摘要可独立重开和导入；失败后重试仍需要原来源可访问。默认从源会话末尾分叉通常没有新增历史可摘要。

摘要请求的已报告用量计入目标分支，不增加主循环步数；源会话记录不变。不同分支包含继承计数，不能直接相加当作项目总费用。

在同一工作区的已有分支之间切换时，可用 `/open <ID> --summary` 携带离开分支的摘要。摘要请求只读取共同前缀之后的完整消息组。目标保留自己的历史，并在后续模型请求中提供成功携带的摘要。反向切换按同样规则读取离开侧的原消息。完全相同的来源复用已保存的摘要。新切换摘要完整覆盖同来源的旧摘要范围时，请求只携带新摘要。部分覆盖、互不相交或缺少可确定消息范围的旧摘要仍可进入请求。

请求或候选摘要超预算、生成失败或按 Ctrl+C 取消时，仍留在当前分支。可重试，或使用不带 `--summary` 的 `/open` 离线切换。没有新增历史时直接切换。此入口不恢复文件，也不重放工具。

## 7. 上下文、项目规则和压缩

每次运行会加载适用的文本规则：用户目录 `~/.coding-agent/`，以及从最近 Git 根目录到工作区的目录链。没有 Git 根目录时只检查工作区；规则不是递归扫描所有子目录。

每个目录依次匹配 `AGENTS.md`、`AGENTS.MD`、`.AGENTS.md`、`CLAUDE.md`、`CLAUDE.MD`，采用找到的首个文件。文本须为 UTF-8，可带 BOM。更接近工作区的规则优先；流式入口会显示加载路径。修改规则后，下一次运行或继续对话会重新读取。

长会话超出输入预算时，会尝试生成自动摘要；失败时按完整消息组截断发送视图。原始历史保留。也可主动压缩并指定重点：

```text
/compact 保留公开接口、已验证结果和未完成事项
```

```powershell
uv run li-agent compact SESSION_ID --focus "保留公开接口和未完成事项"
```

compact 需要模型接口。分支摘要与 compact 摘要分别保存，共同占用输入预算。固定内容仍放不下时会停止并提示超预算，不会假装支持更大的模型窗口。等待原文编辑、等待节点继续或未决工具等状态不能直接 compact。

本地输入预算决定何时压缩。模型实际窗口与输出限制以所用服务为准。应用会在可用时采用服务端返回的输入和输出用量。首次发送、换模型或无法复用相同前缀时改用本地粗估，粗估可能明显高于或低于实际。

### 7.1 可选的 DeepSeek 离线文本计数

模型名为 `DeepSeek-V4.1-Flash` 时，可从[官方模型仓库](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash/tree/main)将 `tokenizer.json` 和 `chat_template.jinja` 保存到同一目录。无需模型权重或 Python 编码脚本。使用 `uv run --extra deepseek` 安装可选依赖并启动。例子使用仓库根目录下的本地文件。

```sh
AGENT_DEEPSEEK_TOKENIZER_DIR="$PWD/output/deepseek-v41-tokenizer-3bd368ab" uv run --extra deepseek li-agent chat
```

也可以在启动目录的 `.env` 中把 `AGENT_DEEPSEEK_TOKENIZER_DIR` 设为该目录的绝对路径。清空变量即可停用。程序首次加载时校验两个文件的 SHA-256，要求与 [固定版本](../../src/agent_ai/tokenization.py) 一致。更新文件后请重启。计数在本地执行，无额外模型请求。未配置、缺少依赖、文件不匹配、图片输入或不支持的推理档位均沿用原估算。保留安全余量，网关可能添加额外内容。

## 8. 导入、导出与记录管理

```text
/export D:/exports/conversation.html
/export D:/exports/conversation.jsonl
/import D:/exports/conversation.jsonl
```

输出目录需要事先存在，且应在会话存储目录之外。已有目标文件不会被覆盖。chat 的导入导出路径可包含空格，直接输入完整路径即可；在 PowerShell 中传递路径时按通常规则加引号。

HTML 用于离线阅读，JSONL 用于结构化存档和重新导入。导出会过滤当前配置中已知的 API key 和 `sk-` 形式字符串。记录可能包含正文、工具输出、代码路径和其他业务信息，JSONL 也可能包含 reasoning 内容。

在 chat 空闲时输入 `/share`，终端显示当前会话按 HTML 导出口径脱敏后的可见正文。核对预览后，下一条命令输入 `/share copy`，将同一份预览纯文本复制到 Windows 剪贴板。提交其他输入或按 Ctrl+C 后，复制前需重新预览。其他平台可在终端手动复制。预览也可用于临时会话，两步都在本地处理，记录仍留在内存。

技能显式调用的消息在 HTML 与 `/history` 中显示原始 `/skill:` 输入及来源/指纹，不展开整段技能正文；JSONL 保留完整冻结消息用于追溯。

导入仅接受本项目支持的完整 JSONL，最大 32 MiB，会校验结构并分配新 ID。默认保留原工作区；必要时显式重绑：

```powershell
uv run li-agent export SESSION_ID D:/exports/conversation.jsonl
uv run li-agent import D:/exports/conversation.jsonl --workspace D:/test/agent-playground
```

重绑只修改工作区绑定，不迁移文件。导入后是否可打开或恢复仍由原状态决定。新摘要和导航记录需要支持它们的版本读取，旧版读取器会拒绝含这些记录的日志。

## 9. 命令速查

### 9.1 终端命令

`li-agent usage ID [--sessions-dir PATH]` 离线查看会话用量和按当前用户单价计算的成本估算，详见[用量与成本估算](#用量与成本估算)。

`li-agent credentials` 查看本地凭据状态，详见[本地凭据状态](#本地凭据状态)。

下表的命令均以 `uv run li-agent` 为前缀。参数详情可离线查看 `--help`，如 `uv run li-agent fork --help`。

| 命令 | 用途 | 常用参数 |
| --- | --- | --- |
| `chat` | 持续对话 | `--workspace`、`--session`、`--continue`、`--temporary`、`--full-screen`、`--max-steps`、`--sessions-dir`、`--verbose-tools` |
| `run [TASK]` | 用位置参数、文本文件或 stdin 提交单次任务 | `--file PATH`、`--stdin`、`--image PATH`（可重复）、`--workspace`、`--max-steps`、`--sessions-dir`、`--no-stream`、`--json`、`--verbose-tools`、`--temporary` |
| `resume ID` | 受保护地恢复未完成任务 | `--recover-context`、`--max-steps`、`--sessions-dir`、`--no-stream`、`--json`、`--verbose-tools` |
| `rpc` | 本地持久 JSONL RPC，默认用 stdin/stdout，可选择回环 TCP | `--listen PORT`、`--workspace`、`--max-steps`、`--sessions-dir`、`--skill`、`--no-skills`、`--trust-project`、`--trust-project-extensions` |
| `sessions` | 列出本地会话 | `--workspace`、`--sessions-dir` |
| `show ID` | 查看状态、摘要和未决工具信息 | `--sessions-dir` |
| `diagnose ID` | 只看诊断，不展开对话或工具参数 | `--sessions-dir` |
| `approval ID` | 默认查看待审批请求；显式决定后处理 | `--decision`、`--token`、`--sessions-dir` |
| `trust-skills` | 持久化项目技能信任决定 | `--workspace`、`--allow/--deny` |
| `trust-project` | 持久化项目运行设置、Skills 与静态资源包的信任决定 | `--workspace`、`--allow/--deny` |
| `trust-extensions` | 持久化项目可执行扩展信任决定 | `--workspace`、`--allow/--deny` |
| `packages install WHEEL` | 安装或升级本地 wheel 静态资源包 | `--scope`、`--workspace`、`--sha256`、[验签参数](../spec/packages.md) |
| `packages update NAME WHEEL` | 更新已安装包，失败保留旧版本 | `--scope`、`--workspace`、`--sha256`、[验签参数](../spec/packages.md) |
| `packages pin NAME VERSION` | 在已安装版本间固定活动版本 | `--scope`、`--workspace` |
| `packages list` | 列出包名、活动版本、来源与已安装版本 | `--scope`、`--workspace` |
| `packages remove NAME` | 移除包及其全部版本 | `--scope`、`--workspace` |
| `name ID "名称"` | 命名会话 | `--sessions-dir` |
| `history ID` | 浏览轮次或消息节点 | `--messages`、`--all`、`--sessions-dir` |
| `tree` | 查看会话分支树 | `--workspace`、`--sessions-dir` |
| `fork ID` | 创建历史分支 | `--turn`、`--message`、`--node`、`--summary`、`--sessions-dir` |
| `compact ID` | 手动压缩 | `--focus`、`--sessions-dir` |
| `export ID 路径` | 导出 HTML 或 JSONL | `--sessions-dir` |
| `import 路径` | 校验导入 JSONL | `--workspace`、`--sessions-dir` |

普通列表、查看、命名、历史、树、分叉、导入和导出可离线使用；`fork --summary`、compact 和任务运行需要有效模型配置。chat 本身要求交互式终端及 API 配置，脚本使用 run 或 resume。

run / resume 正常结束返回 0，未完成返回 1，已捕获的配置、存储或恢复错误返回 2。run 的输入错误也返回 2。不要只凭退出 0 判断代码测试通过。

| 命令 | 成功（0） | 未完成（1） | 错误（2） |
| --- | --- | --- | --- |
| `approval` | 成功查看请求，或审批决定后任务正常结束 | 取消后仍暂停，或批准、拒绝后任务未完成。stderr 给出提示，stdout 保留决定后的状态字段 | 配置、参数、审批校验或存储错误 |
| `fork --summary` | 创建分支并保存摘要 | 已创建分支，摘要未完成。stdout 先给出新分支 ID，再显示原因 | 配置、分叉参数、会话校验或存储错误 |
| `compact` | 保存压缩摘要 | 摘要未完成（含摘要请求超过输入预算），stdout 显示原因 | 配置、参数、会话校验或存储错误，例如没有新增的可压缩历史 |

#### 扩展包

`packages` 接受本地 `.whl`。默认安装 `skills/` 与 `prompts/` 静态资源；`--executable` 同时安装 `extensions/extension.py`，包可只包含该入口。包名与版本取自 wheel 元数据。`--scope user` 写入 `~/.coding-agent/packages`，`--scope project --workspace PATH` 写入项目 Git 根（无 Git 时工作区）的 `.coding-agent/packages`。项目静态资源仍使用项目资源信任。同名静态资源按可信项目本地 > 可信项目包 > 用户本地 > 用户包取值。

可执行包安装后默认停用，需 `packages enable NAME`，加载时还要求当前项目获 `trust-extensions` 授权。安装、启用和更新命令只处理本地文件和索引。以项目包为例：

```powershell
uv run li-agent packages install .\demo-1.0-py3-none-any.whl --executable --scope project
uv run li-agent packages enable demo --scope project
uv run li-agent trust-extensions --allow
uv run li-agent packages update demo .\demo-2.0-py3-none-any.whl --executable --scope project
uv run li-agent packages list --scope project
uv run li-agent packages remove demo --scope project
```

`pin` 在已安装版本间切换活动版本。`list` 显示活动版本、作用域、来源、启用状态和已安装版本。空闲 `/reload` 使启用、更新和移除生效。坏 wheel 或索引写入失败会保留原版本；新版入口加载失败时尝试此前已启用的可用版本，具体边界见[扩展包契约](../spec/packages.md)。

#### 为 run 提供任务

一次只指定一种来源：位置参数 `TASK`、`--file PATH` 或 `--stdin`。指定 `TASK` 或 `--file` 时，run 不读取 stdin。省略这三种来源时，run 自动读取已重定向的 stdin。隐式和显式 stdin 都读到 EOF，连接交互终端时直接报错。文件路径相对于启动目录解析，`--workspace` 指定工具工作区。

文件和 stdin 必须使用 UTF-8，允许开头带 UTF-8 BOM。正文的中文、换行和首尾空白会保留。来源冲突、文件缺失或不可读、stdin 读取失败、UTF-8 解码失败、空任务或全空白任务会在启动 App 前写入 stderr。各输入方式默认使用 stdout 文本格式，可用 `--no-stream` 获取结束时的输出。脚本可以为 `run` 和 `resume` 加 `--json`，按行读取实时事件。该模式的 stdout 只包含 JSON 对象，错误信息写到 stderr。字段和结束语义见 [JSONL 输出契约](../spec/runtime-events.md#jsonl-输出)。

PowerShell 读取文件或传入文本时，可使用以下命令。Windows PowerShell 5.1 默认通过 ASCII 向外部程序发送管道文本，示例为当前终端设置 UTF-8。

```powershell
uv run li-agent run --file ".\任务 说明.txt"
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
"检查 README`n列出运行步骤" | uv run li-agent run --stdin
```

以下用法可在 Bash 和 PowerShell 中使用。第二条通过 Python 直接把文件字节送入 stdin，可保留原始换行和空白并传回退出码。

```text
uv run li-agent run --file "task.txt"
uv run python -c "from pathlib import Path; import subprocess, sys; sys.exit(subprocess.run([sys.executable, '-m', 'coding_agent', 'run'], input=Path('task.txt').read_bytes()).returncode)"
```

#### 让 Agent 检查已有截图

用 `/model` 选择已声明图片输入能力的模型，在 `/tools` 确认能用 `read_image`。例如输入“查看 screenshots/home.png，检查标题是否遮挡按钮，只修改相关 CSS”。工具只读现有文件。改完后需重新生成截图才能核对画面。允许写入时，建议把截图和裁剪图保存到工作区内的 `.li-checks/`，例如 `.li-checks/home.png`。默认权限下，命令能写入系统临时目录不代表图片工具能读取该目录。支持的格式与限制见[图片工具契约](../spec/tools.md#read_image)。

截图随请求发送到当前模型服务，也会保存在会话和导出中。切回文本模型后，历史工具截图会在请求中省略，可继续文本任务。用户用 `/image` 或 `--image` 主动附加的图片仍要求会话使用图片模型。

用 `/plugins` 查看插件是否选用，用 `/plugins info builtin.filesystem` 查看声明，再对照 `/tools` 的本轮开放项和 `/prompt sections` 的指导段。已选插件的工具可能受开关、预设或权限限制。调用记录只表示当前会话分支曾请求同名工具，执行结果见工具卡片。coding 默认关闭独立搜索工具，设置 `AGENT_DISCOVERY_TOOLS=true` 后重启可启用。Todo 需要显式选用。Skills 默认按信任设置发现，匹配时才读取正文。`--no-skills` 关闭自动发现，显式指定的技能路径仍保留。

#### 为 run 附加图片

`run` 可用 `--image PATH` 附加图片，参数可重复；chat 可用 `/image <路径>` 附加文件、`/paste-image` 读取 Windows 剪贴板图片。每次最多 10 张，单张上限 5 MiB；支持 PNG、JPEG、GIF、WebP，按文件内容识别类型，不只看扩展名。`run --image` 路径相对于启动目录解析；chat 的 `/image` 路径同样按启动目录解析。chat 图片随下一次普通消息发送，正文草稿与图片状态分开保留。

```powershell
uv run li-agent run --image .\截图.png --image .\报错.jpg "说明这两张图的区别"
```

图片只发送给**已确认支持图片输入**的模型。在用户设置的 `models` 为已确认的模型设 `imageInput: true`，或在启动目录的 `.env` 或进程环境设置 `AGENT_IMAGE_MODELS`，例如 `AGENT_IMAGE_MODELS=GLM-4.6V`（示例，需核对账号与服务）。显式环境白名单优先，空值关闭图片发送。只有当前请求模型在白名单中才会发送；否则 `run` 直接以退出码 2 拒绝，不创建会话、不请求模型，并在 stderr 说明原因。白名单是显式声明，不是能力探测；列错模型可能得到服务端错误。

图片保存在用户消息的侧车字段中，正文仍为文本，会话、JSONL 导出和重新打开都保留图片，旧文本会话不受影响。图片的发送预算按张数乘以本地保守常量估算，与文件大小、张数上限分开；5 MiB 是本地文件校验上限，不代表任何模型的实际窗口或计费。默认 32000 的有效输入预算下，普通单图和数张图片通常可发送，但真实可接受张数取决于所用服务。超出预算时会给出含图片张数的提示，可减少张数、改用更小图片或提高 `AGENT_CONTEXT_TOKEN_BUDGET`。

#### 从 DeepSeek Harness 调用 Li-Agent

[DSH 工具插件](../../dsh-plugins/li-agent-tool/README.md)通过 `run --json --stdin` 启动独立会话，使用 Li-Agent 自己的模型配置和额度。宿主限定当前会话工作区与权限上限。默认只读，收到待审批状态时须由用户回到 Li-Agent 处理。请先核对插件说明中的启动目录、配置来源和进程权限。

#### 本地 RPC（stdin/stdout）

`rpc` 在 stdin/stdout 上提供单连接的本地持久协议，供脚本或外部程序跨进程提交、停止、查询和订阅运行事件。协议是一行一个 UTF-8 JSON 对象（LF 分隔，接受行尾 `\r`），stdout 只写协议记录，诊断走 stderr。请求用 `type` 指定命令：`submit`（`message`）、`new`（`message`）、`stop`、`status`、`subscribe`/`unsubscribe`、`shutdown`；可选 `id` 会在响应中回显，用于配对。响应是 `type:"response"` 记录，运行事件是 `type:"event"` 记录并沿用 `run --json` 的字段与脱敏。一条连接同时最多一个活动运行，运行中再提交返回忙碌错误；首个 `submit` 创建会话，后续提交在同一连接内续接该会话（被取消等未完成状态下普通 `submit` 被既有守卫拒绝，不自动重放旧轮）。要在同一连接上开始一个与旧会话无关的新任务，用 `new`：空闲时创建全新会话并返回新的 `session_id` 与 `run_id`，旧会话保留可查。`stop` 取消当前运行，`shutdown` 停止并退出（0），仅 stdin EOF（无写失败）也正常退出（0），stdout 断开（可观察写失败）时收尾并保存后稳定以 2 退出（不会因解释器刷新变成 120）。示例请求：

```text
{"id":1,"type":"submit","message":"列出 README 的步骤"}
{"id":2,"type":"status"}
{"id":3,"type":"new","message":"换一个全新任务"}
{"id":4,"type":"shutdown"}
```

完整命令、字段与结束语义见 [本地持久 RPC 契约](../spec/runtime-events.md#本地持久-rpcstdinstdout)。

同机客户端可以使用 `uv run li-agent rpc --listen 0 --workspace PATH`，从 stderr 读取实际的 `127.0.0.1:端口`。启动前在进程环境中设置随机令牌 `AGENT_RPC_TOKEN`，可用 `secrets.token_urlsafe(32)` 生成，并只通过受控渠道提供给客户端。客户端先发一行 `{"type":"auth","token":"<令牌>"}`，成功后再发送普通 RPC 请求。该 TCP 连接是明文，仅适合同机的受信任客户端。每条连接各有运行、会话和订阅状态，并共用启动时配置的工作区和会话存储。`shutdown` 关闭当前连接，Ctrl+C 停止监听。详见 [回环 TCP RPC](../spec/runtime-events.md#回环-tcp-rpc)。

### 9.2 chat 命令

| 命令 | 用途 |
| --- | --- |
| `/mcp`、`/mcp tools` | 查看当前项目的授权配置、启动本地服务并检查工具，见[本地 MCP](#mcp-plugin) |
| `/help` | 查看命令说明 |
| `/session`、`/sessions` | 当前状态及当前工作区会话 |
| `/skills`、`/skills refresh` | 查看技能列表（名称、描述、来源、可见性、诊断）；refresh 重新扫描磁盘，均不请求模型 |
| `/reload` | 空闲时重载 UI 设置、技能、提示模板与受信扩展；内容未变不重复应用，不请求模型 |
| `/image 路径`、`/image`、`/image clear`、`/paste-image` | 附加/查看/清空待发送图片；剪贴板入口仅 Windows |
| `/name 名称`、`/new` | 命名当前会话或切到新会话 |
| `/open ID`、`/open last` | 打开适用的会话 |
| `/history`、`/history --messages`、`/history --all` | 浏览轮次、用户消息或全部节点 |
| `/tree` | 查看分支关系 |
| `/fork`、`/fork 轮次`、`/fork --message N`、`/fork --node N` | 创建并切换分支，可加 `--summary` |
| `/branch-summary` | 展示或重试已有来源的分支摘要 |
| `/compact [重点]` | 手动压缩历史 |
| `/steer 消息`、`/follow 消息` | 运行中调整方向或排队下一项任务 |
| `/pending`、`/take [steer\|follow]`、`/clear-queue` | 查看、取回或清空队列 |
| `/subagents`、`/subagents ID [页码]`、`/subagents turn ID 轮次 [页码]` | [查看子任务及逐轮结果](#43-子-agent-委派) |
| `/subagents roles`、`role 名称`、`models`、`show ID` | [查询角色、模型与子会话](#43-子-agent-委派)，每条命令都以 `/subagents` 开头 |
| `/subagents auto [on\|off]`、`/subagents start 角色 [--model 模型] 任务` | [控制自动委派或手动新建](#43-子-agent-委派) |
| `/subagents send ID 消息`、`/subagents steer ID 消息`、`/subagents follow ID 消息` | [追问、调整方向或排队](#43-子-agent-委派) |
| `/subagents stop ID`、`/subagents deliver ID` | [单独停止或补交子任务](#43-子-agent-委派) |
| `/subagents group`、`group start`、`group show`、`group stop`、`group deliver` | [运行和管理前台只读组](#并行运行只读任务) |
| `/memory` | [预览、确认、召回、合并和遗忘项目笔记](#44-项目记忆) |
| `/knowledge` | [授权来源、本地检索与带引用问答](#45-项目知识库) |
| `/resume` | 恢复适用的未完成轮次 |
| `/export 路径`、`/import 路径` | 导出或导入记录 |
| `/exit` | 退出 |

## 10. 停止状态与排障

先记下会话 ID，用 `diagnose ID` 查看诊断，或用 `show ID` 查看诊断和保存内容。chat 中 `/session` 显示同一份诊断，并把当前进程配置与历史请求信息分开。不要通过删除记录、修改停止原因或放开恢复保护来处理错误。

诊断包括工作区是否存在、本轮已用步数与累计步数、完整快照的已报告用量、未决工具批次、消息与调用统计、compact 摘要覆盖范围、分支摘要数量和错误，以及失败工具的消息节点位置。工具失败位置根据已保存结果的失败文本标记定位，不重新执行工具或展开命令参数。

长历史会按完整工具组分批摘要，每批成功就保存。用 `diagnose SESSION_ID` 查看摘要阶段、已覆盖位置、尝试位置、待处理目标和缺失用量次数。例如已覆盖至 3、尝试至 5、待处理至 5，表示第 4、5 条仍未覆盖。自动摘要失败后，主任务可在预算内继续。历史新增两个完整消息组后，自动摘要可从第 4 条接续。连续失败会延长间隔，最多等 64 组。重新打开会话后可直接接续。也可以用 `compact SESSION_ID` 主动接续。取消后已完成的批次仍可用。若单组缩写后仍超限，请核对任务、路径、保留重点和输入预算。

请求记录按日志顺序列出最近 5 次请求，并补列最近的预算裁剪和自动摘要尝试。先看主请求（main）的消息数变化、保留组和移除组，再看自动摘要结果。local_overflow 表示摘要输入在本地超预算，没有发出摘要请求。stream_error 表示调用阶段发生异常，可对照前一条 summary 的 HTTP 状态或异常类型。applied 表示新摘要已采用。branch_summary 是分支摘要。输入、输出、缓存读取和写入按此顺序显示，unknown 表示缺少报告。

工具提议数不含审批后补写的调用。审批后结果数按已保存的审批结果统计。最近 Bash 退出和最近识别的检查分别定位到消息节点。检查只识别带退出码的常见独立命令，如 `uv run pytest` 和 `git diff --check`。复合命令、脚本内部测试和浏览器操作需要另行核实。非零退出码或最后一次写入、编辑后未识别到检查时会提示待核验。退出码为零也不能证明所有验收项已完成。

主模型调用前记录模型 ID、请求步数、输入估算、输入预算、发出的输出上限设置和发送消息数。会话预算另记录输出预留。记录写入失败时不继续发起该次模型请求。旧记录缺少请求信息时显示 `unknown`。分叉到更早位置时只展示该历史前缀中已有的请求信息。

`input_estimate` 是最后一次主模型请求当时用于预算判断的发送视图估算，包含工具和摘要。新消息或 compact 后需要按当时的视图重新估算。诊断中 `local` 表示通用字节估算，`calibrated` 表示 DeepSeek-V4.1-Flash 的本地校准估算，`prefix_usage` 表示已有前缀使用端点报告值，新增消息单独估算。`tokenizer` 表示使用官方词表和模板，`prefix_tokenizer` 表示前缀使用端点报告值，再加上本地分词增量。查看真实输入量请核对该请求的用量记录。累计 token 仅为已报告数量，不能直接当作完整计费量；未决批次的计数单独显示，不能重复相加。

最新工具结果过大时，主请求会先去掉 Bash 颜色码。裁掉旧历史后仍放不下时，模型会看到结果头尾和带调用 ID 的截断提示。用 `export SESSION_ID PATH.jsonl` 按 `tool_call_id` 查询会话原文。若 Bash 在执行时已截断输出，可按结果中的完整日志路径查阅。无需为找回省略内容重新执行命令。

遇到 `context_overflow`，先运行 `uv run li-agent diagnose SESSION_ID`。最新工具组有可缩减的结果正文时，诊断会给出 `resume --recover-context` 命令。诊断命令显式指定了 `--sessions-dir` 时，建议命令会带上同一目录。恢复先尝试正常请求，仍超预算时会在本次发送视图中省略该批次部分工具结果的正文。完整结果可用 `export SESSION_ID PATH.jsonl` 导出。

会话含图片时，诊断与运行结束会显示图片张数和本地每张估算常量。图片超出输入预算时，可减少张数、改用更小的图片，或在核对模型限制后提高 `AGENT_CONTEXT_TOKEN_BUDGET`。本地 5 MiB 是文件校验上限，不是模型可接受的保证。

恢复仍溢出时，检查用户和项目规则、技能目录及 `AGENT_CONTEXT_TOKEN_BUDGET`。若结果正文对继续任务很重要，可在核对模型限制后调整预算，再运行普通 `resume`。审批、未决工具和无进展状态适用原有守卫。

诊断不会请求 API、触发压缩或自动恢复任务。它过滤当前已知凭据和 `sk-` 形式字符串，默认不展开正文、摘要正文或工具参数；需要查看正文时用 show 或本地导出，分享前仍应人工核查业务内容。新请求诊断记录属于日志格式扩展，旧读取器可能拒绝含这些记录的会话；已有旧日志仍可读取。

| 提示或状态 | 含义及处理 |
| --- | --- |
| 缺少 API key | 检查启动目录的 `.env` 和继承环境变量；不要打印实际密钥 |
| `PermissionDeniedError` | 核对服务端点、账号权限及代理设置；下面列出本项目已遇到的代理情况 |
| Bash 不可用 | 确认已安装 Bash，或设置 `AGENT_BASH_PATH`；工具使用 Bash 语法 |
| 找不到 `rg` | 安装 ripgrep 并加入 PATH，或暂时关闭可选搜索工具 |
| 中文乱码 | 核对命令的输出编码，必要时配置回退编码 |
| `max_steps` | 原轮请求步数达到上限，检查进展后可直接恢复，或用 `--max-steps` 设置新的总上限 |
| `model_empty_answer` | 模型未给出最终正文。先核对已保存的工具结果，避免重复执行 |
| `model_length` | 单次响应被截断。核对终端显示的预算来源，再按提示从最后一个完整结果重试该请求 |
| `context_overflow` | 固定规则、历史、图片或摘要放不进输入预算；检查规则大小、图片张数及配置，不把预算值当成真实模型窗口 |
| 图片模型未确认支持 | 会话含图片但当前请求模型不在生效的图片白名单；切回已确认模型或新建不含图片的会话，不请求模型、不改动已保存会话 |
| `requires_approval` | 命令等待决定。交互式终端可用 `resume ID` 或 `chat --session ID` 打开审批面板 |
| `no_progress` | 相同调用或整批相同失败重复达到阈值。核对结果后用 `/new` 另开任务并说明已有进展，不可直接恢复 |
| `interrupted_tools` 或未决工具 | 工具可能已执行但结果未保存；先检查工作区，禁止自动重放；需要时另开会话说明实际状态 |
| `cancelled` | 任务已中止；先查看是否有未决工具，再判断是否适合 resume |
| `model_error:<类型>` | 模型接口或响应协议失败；类型只到异常类（如 `JSONDecodeError`、`RuntimeError`、`ValueError`），同类内的不同原因不可区分，需结合端点、响应格式与 `request_metrics` 的 outcome 排查 |
| `invalid_response` | 响应缺少结束标记，或结束原因与工具调用不一致；核对端点与模型返回格式 |
| `fork_draft` | 用 chat 打开，编辑原文并显式提交 |
| `navigation` | 用 chat 打开，在选定历史点输入新的继续要求 |
| 会话被锁定 | 检查是否有其他进程正在使用该 ID，等其退出；不要删除锁文件强行并发 |
| 分支摘要失败 | 查看 `/branch-summary` 或 show 中的原因；核对来源、网络和预算后再决定是否重试 |

本项目曾遇到旧环境密钥覆盖 `.env`，以及 Windows 系统代理使 `agi.tongji.edu.cn` 请求被拒绝。**仅当你也使用该中转站，且已核实相同问题时**，可在当前 PowerShell 进程中尝试：

```powershell
Remove-Item Env:\AGENT_API_KEY -ErrorAction SilentlyContinue
$env:NO_PROXY = 'agi.tongji.edu.cn'
$env:PYTHONIOENCODING = 'utf-8'
uv run li-agent chat --workspace D:/test/agent-playground
```

这会让应用重新从 `.env` 读取密钥，并让该主机绕过代理；不修改全局代理设置。其他服务请按实际网络要求配置，不直接照抄中转站名称。

若接口返回 HTTP 403 并提示“当前网络环境不支持”，请核对服务允许的网络。即使没有 HTTP_PROXY/HTTPS_PROXY 环境变量，默认客户端仍可能读取 Windows 或 macOS 系统代理。独立脚本若只传入模型、端点和密钥，还需检查是否遗漏了原有的 NO_PROXY。

对已确认需要直连的目标，可把主机加入启动目录 `.env` 的标准变量（有其他主机时保留并用逗号追加）：

```dotenv
NO_PROXY=agi.tongji.edu.cn
```

只写主机，不写协议或 `/v1`；更换端点后按实际主机调整。保存后退出并重新启动 chat，启动时会加载 `.env`，让该主机绕过代理；其他目标仍按代理配置连接。同名进程环境变量优先于 `.env`，如终端已设置 NO_PROXY，也要核对其值。无需关闭系统代理或更改密钥。应用不会在 403 后自动更换网络重复请求。其他 403 仍需按账号权限、服务策略和网络逐项判断。

## 11. 安全边界与当前限制

<a id="permissions"></a>

### 权限模式与审批

`chat`、`run`、`resume`、`rpc` 和 `approval` 接受 `--permissions` 与 `--approval-policy`。不传时使用 `default` 和 `ask`。例如：

```sh
li-agent chat --permissions read-only
li-agent run --permissions workspace-write --approval-policy never --json "检查测试失败原因"
```

| 权限 | 文件和搜索工具 | Bash |
| --- | --- | --- |
| `default` | 工作区内，保留已授权技能读取 | 工作区是起始目录，可访问区外 |
| `read-only` | 只开放已启用的 read、grep、find、ls | 禁用，含 ! 和 !! |
| `workspace-write` | 工作区内读写，保留已授权技能读取 | macOS 限制写入，Linux 使用 Bubblewrap，隔离不可用则拒绝 |
| `full-access` | 可访问系统用户有权访问的区外路径 | 无项目写入沙箱，仍检查命令 |

`ask` 遇 ASK 暂停，非交互入口返回暂停状态。用同一权限参数查看并决定请求。`never` 遇 ASK 直接拒绝，只有显式选用 **full-access + never** 且没有项目限定时才自动执行 ASK。DENY 始终拒绝。选择完全访问前，请确认任务需要读写项目外文件。

在空闲聊天中输入 `/permissions` 查看生效值和限制来源。用 `/permissions workspace-write ask` 切换，省略审批项则保持原值。提高权限或改变审批需在交互终端再次输入大写 `YES`，其他回答取消。先处理待审批请求。切换不写入设置文件。打开其他会话或新建会话时，聊天内新增授权受启动配置限制。

项目设置、模型输入、历史和分叉记录均不能授予权限。Plan、Review、Minimal、宿主上限和工具白名单继续生效。项目写入限制下关闭扩展工具、委派、记忆及待办工具。进程内插件仍是受信代码。权限模式不隔离网络、应用日志或会话存储。

### 工具环境中的密钥

Bash 不再自动获得 Li-Agent 的模型、搜索和 RPC 凭据变量，也会排除用户设置中的 `apiKeyEnv` 变量。普通构建变量仍可用。grep 和 find 只向 rg 传递少量目录变量。若这些工具提示用户设置或凭据引用无效，请检查 `~/.coding-agent/settings.json`。更改环境后，旧审批可能需要重新确认。

请将凭据放在项目外。内置文件工具拒绝 .env、私钥和仓库元数据等常见路径，具体见[工具契约](../spec/tools.md)。普通 Bash 仍能访问当前用户可读的文件。Linux 受限 Bash 能看到整个工作区，含其中的密钥、套接字和挂载点。请使用不含这些内容的独立目录。长输出日志保存在本地，请核对后自行清理。

新审批自提出起 15 分钟内有效，超时后请拒绝旧请求并重新发起。旧记录使用会话日志的修改时间。若结果未确认，请先检查实际文件及进程，禁止自动重放。

紧急停用时在用户主目录的 .coding-agent 下创建名为 STOP 的空文件。运行时在后续工具、模型请求及 MCP 启动前检查。需要立即中止时请同时用 Ctrl+C 取消，核对未决记录。解除风险后移走 STOP 并重新启动。此开关不隔离受信插件代码，也不禁止直接调用底层函数。

请将敏感文件放在受保护位置。按变量名过滤无法防止命令从磁盘或其他变量读取同一份密钥。[适用范围](../spec/tools.md#tool-environment)

### Linux 工具插件隔离

工具型插件可通过用户级设置启用独立进程。启用前在工作区外安装 Bubblewrap，并确认系统提供 /usr/bin/python3 和可用的用户命名空间。用户目录的 `~/.coding-agent/settings.json` 顶层设置示例如下。把项目根、入口文件的可信 SHA-256 及工具声明替换为实际值。

```json
{
  "isolatedPlugins": {
    "/work/demo": {
      "project:demo": {
        "sha256": "<入口文件的64位小写十六进制摘要>",
        "tools": {
          "sample": {
            "description": "格式化输入文本",
            "parameters": {
              "type": "object",
              "properties": {"text": {"type": "string"}},
              "required": ["text"]
            }
          }
        }
      }
    }
  }
}
```

使用现有 .coding-agent/plugins/demo.py 和 demo.json，清单仅声明 tools 能力，不声明配置键。入口用 register(ctx) 调用 ctx.tools.register 注册同名 Tool。用户目录插件将 project:demo 换为 user:demo。此模式仅支持无状态的工具和系统 Python 标准库，不提供宿主回调、项目文件或网络。可返回 ToolResult 的成功标记和文本，不能传回图片、审批或授权信息。工具参数是插件能看到的数据，避免传入私密内容。

只要配置中存在 isolatedPlugins，CLI 就会对所有项目关闭进程内扩展加载，未列出的项目没有隔离工具。显式禁用扩展也禁止隔离工具。SDK 可设置 `Config(isolate_plugins=True, ...)`，授权仍取自用户文件。变更后重启客户端，检查 /tools。移除单个授权会使其已有工具失效。保持空对象可继续关闭宿主扩展。删除整个字段前先核对旧扩展授信，防止重启后恢复进程内运行。隔离失败时不会自动切回宿主执行。

### 调用限额与安全记录

在用户目录 ~/.coding-agent/settings.json 顶层按需加入以下字段。项目配置不能修改这些字段。以下示例允许每个父会话及其委派子任务合计预留 40 次模型请求和 80 次工具分发。

```json
{
  "maxModelRequests": 40,
  "maxToolCalls": 80,
  "maxActiveSeconds": 600,
  "maxParallelCalls": 3,
  "securityAudit": true
}
```

四项上限均为正整数，默认不限。maxActiveSeconds 按至少一项受控调用在途的累计秒数计时，重叠区间只算一次。maxParallelCalls 限制同时预留的调用数，等待子任务的委派工具不占用并发槽。单独打开 securityAudit 或设置任一上限就会记录两类计数。主请求、重试、摘要及手动档位探测分别计次。工具请求交给 Bash 做策略判断和经批准后真正执行是两次分发。失败或中断不退回预留次数。超额拒绝对应的新分发，浏览器停止和运行时清理不消耗分发额度。恢复或重新打开同一个会话继续计数。独立新会话、其他存储、手工输入的本地 shell 快捷命令和直接调用底层函数不纳入此计数。

运行 `uv run li-agent diagnose SESSION_ID --security` 查看 JSON。用 request 关联提议、分发及结果。exhausted 表示额度耗尽，revoked 表示执行资格失效，unknown 或只有 dispatch 时请核对文件和服务端记录，避免重复执行。写入失败时先停止后续操作，检查会话目录权限、剩余空间和记录完整性，核实现场后再恢复。

计数和最近 2048 条事件保存在会话目录的父会话 ID 对应的 .security.json 文件，临时模式只存在内存。该文件独立于会话正文，归档或清除会话时不会自动删除。父子任务均已结束且无需恢复、追溯时再清理对应文件。删除文件会丢失计数。请使用受保护的独立会话目录。在 POSIX 系统上可在开始新审计前，使用受信密钥管理工具在 `~/.coding-agent/audit.key` 放置 32 字节随机二进制密钥。文件应由当前用户独占，权限 0600，禁止链接。已启用的磁盘审计将用 HMAC-SHA256 校验记录和所属父会话。启用此选项后，已有未认证记录将无法继续追加，请保留历史并开新会话。密钥丢失、内容被修改或记录被调换时会拒绝读取或追加。该检查无法识别删除、回滚到旧副本或能同时取得密钥的同账户程序。

在 `~/.coding-agent/` 下创建 `STOP-父会话ID` 可停用该父会话的委派子任务。全局 STOP 也会尝试取消在途模型请求、工具和已批准命令。运行时约每 150 毫秒检查一次，阻塞中的同步代码可能延迟响应。取消无法撤回已发生的外部操作。宿主崩溃可能留下仍在占用的计数，请先核对实际状态。

### 路径与执行边界

默认情况下，edit、write 检查解析后的路径并限制在绑定工作区内；read 另允许当前已登记技能的只读资源，范围见下方 Skills 说明。write 可以创建文件和父目录，也可以替换文件内容；edit 用于精确局部修改。默认模型可调用 read、bash、edit、write，可选启用 grep、find、ls。

需要把模型工具的写入限定在项目内时，把工作区设为目标目录，在任务里单独写明“写入范围：项目内”。识别后整个会话沿用该限制，审批也不放宽范围。macOS 本地 Bash 的临时文件和长输出日志会写入项目，注意不要误提交。Linux 需要系统 Bash 和可信的 /usr/bin/bwrap 或 ~/.local/bin/bwrap。命令在 /work 访问项目，/tmp 是独立临时目录，不能访问宿主网络。其余平台拒绝受限 Bash。任意自然语言表述或子目录名称不保证被识别，详见[工具契约](../spec/tools.md#project-only)。

默认情况下，Bash 的工作区是初始目录，命令规则会拒绝部分危险命令或暂停需审批的命令；这**不构成文件系统沙箱**。命令仍可能访问工作区之外的路径。使用前应理解任务和所用项目的风险。

需要审批的命令不会因模型说“同意”而执行。批准来自明确的用户入口，审批参数不在模型工具 Schema 中。程序不保证外部工具副作用恰好执行一次。若你自行完成被暂停的工作，应另开会话明确告知实际操作，不要再批准旧工具请求。

图片输入支持 `run --image` 文件入口，以及 chat 的 `/image` 文件附加与 Windows `/paste-image` 剪贴板粘贴；[DeepSeek-V4.1-Flash 视觉样例](../reports/20261221-vision/README.md)覆盖多图、追问与截图读数。非 Windows 剪贴板和原生终端窗口尚未验证。图片能力依赖显式配置的模型白名单，不是自动探测，5 MiB 是本地文件校验上限而非模型接受保证。其他能力和已知限制见[功能清单](features.md)。

若要进行编程能力评测，请阅读 [评测任务说明](../../evals/tasks/README.md)。固定五题结果只代表选定子集，不是完整基准成绩，也不能替代真实项目使用验收。
相关文档：[文档导航](../README.md)、[功能清单](features.md)、[实现契约](../spec/runtime-events.md)、[阶段记录](../history/archive/day08-log.md)。

## 12. 模型切换与运行指标

输入 `/model` 可查看当前模型和候选，每项显示图片输入状态和推理级别。聊天启动时，客户端并发向已配置且凭据可用的服务商发送 `GET /models`，只携带各自的认证信息，不发送会话或工具。地址须为 HTTPS 或回环 HTTP，不跟随重定向。启动最多等待 1.5 秒，目录不可用时保留原有选项。输入 `/model refresh` 可再次拉取，随后用 `/model` 选择新增模型。刷新只合并候选，不会自动切换或改写用户设置，也不会推断图片能力。

单端点的本地目录由当前启动模型、已有 `AGENT_FALLBACK_MODELS`／`fallbackModels`，以及用户 `~/.coding-agent/settings.json` 的顶层 `models` 组成。候选共用启动时的端点和凭据。以下用示例模型 ID 展示配置。

```json
{
  "models": {
    "reasoning-model": {"reasoningEffort": "high", "reasoningEfforts": ["low", "high"]},
    "vision-model": {"imageInput": true},
    "backup-model": {}
  }
}
```

`reasoningEffort` 支持 `none`、`minimal`、`low`、`medium`、`high`、`xhigh`、`max`。省略或填 `null` 时沿用端点默认。在聊天中用 `/effort` 查看当前模型的选择和已知档位，用 `/effort high` 调整。`/effort default` 清除显式值，主请求和摘要请求都会省略该参数。`none` 是显式档位。选择按服务商和模型区分，只在当前聊天进程生效，`/model` 同步显示。

用户设置 `reasoningEfforts` 优先于目录中的 `supported_reasoning_efforts`、`reasoning_efforts` 或 `reasoningEfforts`。已知范围外的选择被拒绝，原设置保留。没有声明时显示未知，允许显式尝试客户端支持的值，服务商可能拒绝。普通 `/effort` 只读本地状态。

输入 `/effort refresh` 会向当前模型发一次带无效档位的最小请求，从参数校验错误中读取端点明确列出的档位。**如果端点接受或忽略无效参数，可能计费。** 探测不携带历史、工具或项目内容，不会自动重试。只支持 Chat Completions 和 Responses。启用会话预算或审计时，先打开会话再刷新。

结果在当前聊天进程内按服务商、协议、地址、凭据和模型分别缓存。成功后优先采用探测结果，同时遵守本地 `reasoningEfforts` 限制。若当前选择不在列表中，界面会提示，原选择不变。刷新失败保留上次结果。端点未明确列出档位时，仍可能显示未知。

403 后可用 `/model backup-model` 显式切换，再用 `/resume` 继续原轮。切换会保存用户选择，恢复或后续输入会触发请求。中转站整体拒绝访问时，同站模型也可能失败，请求照常计入本轮步数。

模型选择保存在会话追加日志中，重开或普通 resume 使用已保存选择。重开时该模型必须仍在目录中。`run` 和非交互 `resume` 不自动拉取目录，要跨进程稳定复用动态发现的模型，请将它加入用户设置。历史请求保留当时使用的模型。模型错误会话可用 `chat --session ID` 打开后切换。审批、无进展和未决工具状态禁止切换。模型切换后的恢复遵循[步数配置规则](#3-配置参考)，新追问使用新轮的设置。

含图片的会话在发送前会按实际请求模型复查图片能力：切到不在生效的图片白名单的模型时，`resume` 和 chat 追问都会明确报错，不请求模型，也不改动已保存会话或消费待提交输入；切回已确认模型后继续沿用原轮与图片。纯查看、取消和无需模型的恢复不受影响。

交互底栏显示运行状态、模型、工作区、会话、生效预算和已记录请求的指标。窄屏简写预算和用量，其余可查看 `/session`。`TERM=dumb` 使用无动态底栏的简化输入，正常支持 ANSI 的终端可设置 `TERM=xterm-256color`。一轮执行后显示本次耗时与平均 TPS（输出 token / 执行时间，包含工具、摘要与等待）。恢复原轮时统计本次执行片段，`/session` 可查看保存的最近片段。已完成会话 resume 不新增指标或日志。

指标口径：`↑` 是含缓存的输入合计，`↓` 是输出，R/W 是缓存读取/写入；未缓存输入 = 输入合计 − R − W，总量 = 输入合计 + 输出，避免缓存重复相加。最近 CH = 最近一次主模型请求的缓存读取 / 输入合计，零输入或字段缺失显示 `?`。主请求和自动/手动/分支摘要的请求指标分别保存，底栏汇总所有已记录请求；失败或取消没有收到最终 usage 时也保留一条未知指标。任一请求未报告某字段，该累计字段显示 `?`，不是零；既有快照中的已报告累计输入/输出仍单列可查，不把新指标再次回灌累计计数。

旧日志没有新指标，因此底栏显示未知；导入/分叉保留所选日志前缀中的指标，表示继承的历史，不代表又花费一次。新日志记录每次实际请求的模型、结果分类、用量及请求耗时，不保存接口异常正文。中途异常、断流、退出或取消时，本次请求的用量一律记为未知（即使已收到 usage 分片也不计入），不按 0 计；模型窗口以端点证据为准，底栏输入预算仅为应用配置。接口的输入或输出计数缺失或无效时，用量也显示为未知，完整回复仍按正常流程保存。接口报告的合法零值显示为零。

### 多服务商配置和历史确认

在用户文件 `~/.coding-agent/settings.json` 中合并以下字段。示例 ID 需要换成账号可用的模型，`imageInput` 只在确认支持后启用。项目设置不能添加服务商。原有 OpenAI 兼容配置无需迁移。

```json
{
  "model": "@claude/your-claude-model",
  "providers": {
    "claude": {
      "protocol": "anthropic",
      "baseUrl": "https://api.anthropic.com/v1",
      "apiKeyEnv": "LI_CLAUDE_KEY",
      "models": {"your-claude-model": {"imageInput": true}}
    },
    "google": {
      "protocol": "gemini",
      "baseUrl": "https://generativelanguage.googleapis.com/v1beta",
      "apiKeyEnv": "LI_GEMINI_KEY",
      "models": {"your-gemini-model": {}}
    },
    "compat": {
      "protocol": "openai",
      "baseUrl": "https://gateway.example/v1",
      "apiKeyEnv": "LI_COMPAT_KEY",
      "models": {"your-model": {"reasoningEffort": "high"}}
    }
  }
}
```

每项 `apiKeyEnv` 填环境变量名，在进程环境或启动目录的 `.env` 单独赋值。只保留要用的条目，缺失、空白或重复的凭据会禁用对应服务商，其他可用模型仍可使用。`/model` 会显示原因。若默认模型不可用，请先补齐凭据或修改默认模型再启动。地址需包含版本路径，不含凭据、查询参数或请求方法。使用 HTTPS，本地回环可用 HTTP。客户端不跟随重定向。`credentials` 仍只检查旧连接。

- 仅用新配置时，移除旧 `AGENT_MODEL` 行或改为完整的 `@服务商/模型`，显式空值会覆盖用户默认。保留旧三项并以普通模型名启动时，旧目录与新增的限定名同时可选。相同模型名按服务商区分。每个服务商的本地 `models` 与其远端目录合并。Anthropic 和 Gemini 不开放推理档位调整。
- 使用 [Responses API](https://developers.openai.com/api/docs/guides/function-calling) 时，把对应服务商的 `protocol` 设为 `responses`，保留以版本号结尾的 `baseUrl`。主请求与摘要使用 `/responses` 和 `reasoning.effort`。`openai` 与旧单端点继续使用 `/chat/completions` 和 `reasoning_effort`。切换协议也需确认历史传输。具体支持范围见[实现契约](../spec/context.md#模型目录与协议)。
- 在聊天中输入 `/model` 查看目录，输入 `/model @google/your-gemini-model` 选择。已有会话跨端点时先核对提示中的目标和历史范围，愿意传送再输入 `/model @google/your-gemini-model --confirm-history`。不愿传送就保留当前选择，或用 `/new` 新建会话再选。切换操作本身不发请求，下一次追问、恢复或摘要使用新端点。运行中不能切换，不会自动重放工具。
- 新会话保存服务商、协议和地址的摘要，单端点配置也会绑定。多服务商还保存限定名。旧单端点会话没有原始地址可供比对。重开时重新匹配本地配置，缺失或地址变化会阻止发送。启用多服务商后，旧会话首次发送前也需明确绑定。跨端点分支摘要会被阻止。历史用户图片不兼容、工具参数无法转换时保留原选择，历史工具截图在纯文本模型上沿用省略规则。
- [Anthropic Messages](https://platform.claude.com/docs/en/api/messages/create) 使用 [SSE 分块](https://platform.claude.com/docs/en/build-with-claude/streaming)，未指定输出上限时请求 8192 token。[Gemini streamGenerateContent](https://ai.google.dev/api/generate-content) 使用 SSE 中完整的 `functionCall` 和对应的 `functionResponse`，同端点同模型续接时回传工具签名。未启用可选的增量参数模式，遇到不完整参数会停止。两者复用原工具权限、审批和事件循环。仅完成模拟测试，未验证真实账号、模型限制和计费。

### 用量与成本估算

`uv run li-agent usage SESSION_ID` 读取指定会话的逐请求指标，按记录的模型 ID 匹配用户 `~/.coding-agent/settings.json` 中的 `models.<模型>.pricing`。命令只读会话记录，无需配置模型连接。以下单价为合成示例。

```json
{
  "models": {
    "example-model": {
      "pricing": {
        "currency": "USD",
        "perTokens": 1000000,
        "input": "2.50",
        "output": "5",
        "cacheRead": "0.20",
        "cacheWrite": "3"
      }
    }
  }
}
```

`currency` 使用三个大写字母，`perTokens` 是每个单价对应的正整数 token 数。四项单价接受有限非负十进制数，支持 JSON 数字和字符串。可省略未知单价或填 `null`，显式的 `0` 是零费率。错误的价格配置由 `usage` 报告，模型运行沿用已有目录设置。

`input` 对应未缓存输入。每个请求按「未缓存输入 × input + 输出 × output + 缓存读 × cacheRead + 缓存写 × cacheWrite」除以 `perTokens` 估算。输入总量已含缓存，先扣除读写再算未缓存。输入为零时可确定缓存读写也为零。缺用量、非零输入的缓存拆分或有用量类别的单价时，该请求标为未估算。

报告列出按模型的用量、当前单价、估算覆盖和缺失原因。同币种的可估算请求合计，多个币种各列小计。主请求、重试和摘要沿用各自指标，同一条记录只计一次，快照的累计 token 不再相加。分叉和导入按各自会话内保留的记录展示，继承的请求仍是原历史请求。

金额按检查时的配置估算，记录中未保存历史价格和端点。更改单价后可重新查看估算。实际费用以账单为准，结果仅覆盖可估算的已记录请求。

## 13. 工具输出与重试

Bash 参数为 `command` 和可选 `timeout`（秒，允许小数）；timeout 必须有限、大于 0、最大 2147483.647 秒，省略时默认 120 秒。长构建可显式传入更大值。超时后先检查文件和进程状态，已有副作用不会回滚。旧待批命令见[审批契约](../spec/approval.md#契约版本)。未知字段、空命令、空字节及非法超时在启动前拒绝。

工具只返回尾部最多 2000 行或 51200 字节，先达到者生效；正常短输出不创建日志，超过阈值时创建单个 `li-agent-bash-*.log`，结果的 `full_output_path` 是完整日志的绝对路径。日志位于系统临时目录，结束、超时或取消后保留，需手动清理；本版无自动轮转、配额或自动清理。截断范围、部分末行、完整日志入口和耗时独立显示。

在 chat 中双击工具卡片标题，可浏览该次调用的完整参数与已保留的结果。`--verbose-tools` 可默认展开参数与返回。需要查看工具截断前的原始 Bash 日志时，打开返回中列出的本地日志路径。run/resume/chat 的流式入口消费工具更新，文本回退输出快照。`--no-stream` 在结束后显示 Bash 最终尾部、状态及日志入口。NO_COLOR 保持无色。审批前不执行也不产生工具输出，批准并通过执行前持久化校验后才显示新的实际执行块；未决工具仍不能重放。

模型以 `stop` 结束但正文为空或仅含空白时，若仍有步数，系统会额外请求一次补答。补答计入步数和用量，禁用工具，不自动重试。

`AGENT_MODEL_MAX_RETRIES` 默认 2，范围 0～10，0 关闭。仅主模型请求在尚未收到任何响应事件时，对连接/超时及 HTTP 408、429、5xx 做有限重试；401/403、配置或协议错误、已经收到分片后的断流不重试。等待依次为 1、2、4…秒，结合有效的 Retry-After 秒数或 HTTP 日期，单次等待最多 30 秒。可见提示包含尝试次数、错误类型、等待时间，Ctrl+C 可取消等待和请求。重试后的响应若仍不合法或模型因输出上限停止，会先结束该次重试提示，再按停止原因退出。此设置不控制[分批摘要的重试与接续](../spec/context.md#分批摘要与恢复)。

细节见 [工具契约](../spec/tools.md)、[重试策略](../spec/retry.md)、[审批契约](../spec/approval.md)。

## 14. 精确回复格式

用户或适用项目规则规定精确回复格式时，系统提示要求只返回该格式指定的内容；通用修改/路径/验证汇报仅用于未规定回复格式的开发任务。规则在每次运行/继续时重新加载，原历史不改写；不保证所有模型每次严格服从。细节见 [上下文契约](../spec/context.md)。

## 15. Skills 使用

技能文件使用 UTF-8 `SKILL.md`：

```markdown
---
name: receipt
description: 票据归档：生成带归档编号的回执时使用。
---
先读取 references/format.txt，再按用户要求生成回执。
```

启动时仅名称、描述、位置进入模型上下文；匹配任务后模型先用 read 读取正文，再按需读取引用。`disable-model-invocation: true` 隐藏初始目录条目，仍可显式调用，不是保密或权限隔离开关。

项目技能默认不加载；以下决定只授权资源加载，不批准 Bash 命令：

```powershell
# 仅本次允许项目技能，run/resume/chat 均支持
uv run li-agent run "生成回执" --workspace D:/work/demo --trust-project-skills
# 持久化到用户 ~/.coding-agent/settings.json；拒绝用 --deny
uv run li-agent trust-skills --workspace D:/work/demo --allow
# 显式额外根；--skill 可以重复，--no-skills 仍保留这些额外根
uv run li-agent run "/skill:receipt 归档编号 QX-204" --workspace D:/work/demo --no-skills --skill D:/my-skills/receipt
```

项目范围内的显式路径也要求项目信任。`--no-trust-project-skills` 可覆盖持久化允许，仅本次拒绝。信任绑定真实项目根，不能由项目自己的配置授予。

Skills 只使用以下 JSON 配置子集；文件为用户 `~/.coding-agent/settings.json` 和可信工作目录 `.coding-agent/settings.json`：

```json
{
  "skills": ["../shared-skills/receipt"],
  "noSkills": false,
  "enableSkillCommands": true
}
```

布尔配置优先级为命令行 > 环境 > 可信项目 > 用户 > 默认；路径数组按项目覆盖用户，环境 `AGENT_SKILL_PATHS`（JSON 字符串数组）和重复 `--skill` 追加路径。环境开关为 `AGENT_NO_SKILLS`、`AGENT_ENABLE_SKILL_COMMANDS`。CLI 的 `--skills` 恢复自动发现，`--no-skill-commands`/`--skill-commands` 控制显式入口。

发现顺序、冲突诊断、读取边界与文件大小限制见 [Skills 契约](../spec/skills.md)。chat 中用 `/skills` 查看列表与快照指纹、`/skill:` 前缀补全名称；`/skills refresh` 报告新增/移除/正文变化；`/reload` 在空闲时一并重载技能、提示模板与 UI 设置，内容未变不重复应用。修改在下一轮或 refresh/reload 后生效，运行中的工具批次不会中途换表；历史与导出视图显示原始 `/skill:` 输入及来源/指纹，JSONL 保留完整正文。

## 16. 开发者接口

Python 程序可通过 `from coding_agent.sdk import AgentSession, Config` 调用同一运行时。首次 `await session.submit(message)` 创建持久会话。保存 ID 后，可构造一个绑定该 ID 的句柄，使用 `await session.resume()` 恢复。订阅、取消和完整用法见 [Python SDK](../spec/sdk.md)。

应用可通过 `BashOptions` 注入 Shell 路径、执行后端、命令前缀和纯上下文 hook；契约与纯度要求见 [工具契约的应用注入一节](../spec/tools.md#应用注入bashoptions)。

## 17. 提示模板

把常用提示保存为 `~/.coding-agent/prompts/名称.md`，或放到可信工作区的 `.coding-agent/prompts/名称.md`。例如 `review.md` 正文为“检查 $1，重点关注 ${2:-正确性}”。同名时按可信项目本地 > 可信项目包 > 用户本地 > 用户包取值，未信任项目资源不参与。

在 chat 输入 `/prompts` 查看名称、位置和同名诊断，用 `/prompt:review "src/main.py" "错误处理"` 提交。运行中可用 `/follow /prompt:review "src/main.py"` 排队，非交互可用 `li-agent run '/prompt:review "src/main.py"'`。展开后的正文作为一条用户消息进入历史。占位符与信任规则见[提示模板契约](../spec/prompt-templates.md)。
