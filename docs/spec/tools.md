# 工具契约

本文定义编程工具的参数、输出、截断、日志、超时与进程清理。用户操作方式见 [产品说明书](../product/manual.md)，事件字段见 [运行事件协议](runtime-events.md)。

本地 MCP 服务按工作区授权，动态工具使用保留前缀 `mcp__`。见[本地 MCP 工具契约](mcp.md)。

可选的网页抓取、搜索与隔离浏览器使用[网页工具契约](web.md)。

## 默认工具集

coding 默认注册 read、edit、write、bash，当前模型已声明图片能力时增加 read_image并绑定工作区；`AGENT_DISCOVERY_TOOLS=true` 时额外注册 grep、find、ls。grep 和 find 直接启动 PATH 上的 ripgrep（`rg`），ls 在磁盘线程中读取一层目录；三者共用工作区路径检查与输出上限。

默认情况下，read、edit、write 在访问文件前检查解析后的目标路径，限制在绑定工作区内；read 另允许当前已登记技能的只读资源。write 自动创建父目录，与 edit 共用同目录临时文件和等待磁盘操作收尾的机制。

## 宿主权限

[模式表与操作示例](../product/manual.md#permissions)。SDK 使用 `Config(…, permissions="workspace-write", approval_policy="ask")`。宿主可另设 `permission_limit`，从低到高为 read-only、workspace-write、default、full-access，取较低值。上限默认 full-access，自身不授予完全访问。Plan 和只读预设继续限制工具。未声明参数不能覆盖宿主绑定。工具只在所属轮次内有效，子任务沿用父配置且不得再次委派。

read、read_image、edit、write、grep、find、ls 按真实目标路径检查。仅有效 full-access 可解除一般工作区路径限制。明确的项目限定优先，与 workspace-write 共用下方写入限制。路径检查不能防御并发替换目录等文件系统竞态。只读工具表不限制受信 Python 插件自身的文件访问。

## read

- 默认读取 400 行；结果提示仍有剩余时，调用方须用 `offset` 继续。
- 行号、截断、编码及路径错误必须明确；图片读取与消息发送不属于本工具。

## read_image

- builtin.filesystem 提供只读调用 `read_image(path)`。只接受非空文件路径，按绑定工作区解析。沿用文件权限和项目限定，不借用技能目录授权。minimal、review 的工具允许列表未包含此工具。
- 单帧 PNG、JPEG（.jpg 或 .jpeg）、WebP，扩展名与内容须一致。最多 5 MiB，单边最多 8192 像素，总计最多 1600 万像素。限长读取后用 Pillow 校验并解码同一份数据，不缩放、不截图、不写临时文件。
- 需要生成截图或裁剪图且允许写入时，优先保存在工作区内的 `.li-checks/`，用相对路径读取。路径越界时返回请求路径、工作区和重试建议，不自动移动文件或扩大授权。
- 失败、拒绝或结果被隐藏时无图片。成功时结果正文仅含文件信息，图片按[会话协议](runtime-events.md)随配对结果保存。取消时等待磁盘线程结束，遵循已有中断恢复规则。

## write / edit

- write 创建文件或完整写入，可创建父目录；edit 用 `old_string / new_string` 精确匹配，要求唯一出现，匹配失败时返回最相似片段，不修改文件。
- 写入使用同目录临时文件；失败不损坏原文件；取消时等待在途写入结束后释放锁。
- 成功的 `edit` 在 `ToolResult.meta.edit_diff` 中记录输入路径 `path`、新增行数 `added`、删除行数 `removed` 以及 `rows`。每行是 `[标记, 旧行号, 新行号, 文本]`，缺位的行号为 `null`。标记为 `@` 的行描述变更段范围或文件末尾换行信息。Diff 来自此次写入的前后文本，变更段两端各保留最多三行上下文。模型和会话快照继续使用原有的文本摘要。

<a id="project-only"></a>

## 仅项目内写入

用户消息包含“写入范围：项目内”“仅在项目内写入”等明确限定时，应用按已绑定工作区根执行。后续请求和审批继续从用户历史核对。系统提示提醒临时文件与清理也受限。仅暴露内置工具，关闭委派和扩展工具。拒绝和审批分类保持原优先级。审批时绑定实际命令、目录与含临时目录的环境。

macOS 本地 Bash 通过 /usr/bin/sandbox-exec 约束自身及子进程的文件写入，允许工作区和 /dev/null。临时目录变量 TMPDIR、TEMP、TMP 与长输出日志指向工作区。其他平台、不可用的执行器、注入后端或越界 cwd 不执行受限命令。普通文件工具仍做真实路径检查。规则不隔离网络、其他服务、已加载扩展自身代码、宿主外部手动 Shell、应用会话与配置存储。自然语言模式不解析任意路径或更窄的子目录。

## bash 参数

- 公开参数只有 `command` 和可选 `timeout`（秒，允许小数）。`timeout` 必须有限、大于 0、最大 2147483.647 秒；省略时不设超时。
- 未知字段、空命令、空字节及非法超时在启动前拒绝。模型不能设置后端、环境或审批选项。
- 旧参数 `timeout_sec` 只允许从结构完整的历史审批读取，必须是范围内正整数，保留原参数及历史 token；新请求不接受。

## 输出采集与截断

- 默认使用异步 stdout/stderr 管道，按回调接收顺序汇入同一增量 UTF-8 累积器，不承诺两个流的操作系统全局写入顺序。
- 增量 UTF-8 解码，跨块中文/emoji 保持完整，非法字节替换为 `�`，开头的 UTF-8 BOM 按 Pi 规则消耗。原生命令确实输出其他编码时，用 `AGENT_BASH_FALLBACK_ENCODING` 显式指定整个输出流的兼容编码（如 `gbk`），不自动猜码。
- 工具只返回尾部最多 2000 行或 51200 字节，先达到者生效；优先保留完整行，仅超长末行允许部分截取。
- 正常短输出不创建日志；超过原始字节、解码字节或行数阈值时创建单个 `li-agent-bash-*.log`，包含完整原始合流字节，非法字节也保留。结果的 `full_output_path` 是该日志的绝对路径；正在执行的截断快照可以读取同一路径，结束时冲刷关闭。
- 日志创建、写入、flush 或 close 失败会报告失败，不发布虚构路径。日志位于系统临时目录，正常结束、超时或取消后保留；本版无自动轮转、配额或自动清理。
- 运行时按 dirty 标记最多约每 100ms 发布有界快照；最后一块后静默仍更新，收尾强制最终快照并停止计时。
- Bash 折叠显示最近 5 个视觉行和此前省略量；展开保留完整参数与实际尾部结果；截断范围/部分末行、完整日志入口和耗时独立显示。

## 进程与取消

- Windows 使用 Job Object（含 kill-on-close）拥有整个进程树；POSIX 使用独立进程组，正常退出、SIGTERM、SIGHUP 走取消收尾。
- 应用保留 `PYTHONIOENCODING=utf-8`、`PYTHONUNBUFFERED=1` 适配，其余环境从应用继承。默认情况下工作区仅作为 Bash 的初始目录，项目内写入模式另见上文。
- 父退出后按 100ms 管道空闲宽限结束，持续输出重置宽限；读任务停止后关闭句柄。
- 取消即使日志 close 失败也继续传播并附带不确定性，不伪装成可恢复的工具失败结果；未确认结果按未决工具处理，不自动重放。

## Shell 选择

按以下顺序选择：显式绝对路径（`AGENT_BASH_PATH` 或应用注入）→ Windows 已知 Git Bash 位置/PATH（保留通过 Git cmd 目录定位相邻 bin 的兼容规则，优先于旧 WSL）→ Unix `/bin/bash`、PATH 上的 bash/sh 回退。

普通 Shell 使用 argv 的 `-c`；Windows 旧 WSL 入口使用 `-s` 和 stdin，并在 WSL 内以同一 POSIX 后端监督进程，防止父退出导致桥接断开、后代尾部丢失。该分支要求 WSL 内 Python 3.12+、`wslpath` 及可访问的应用安装目录；缺少时明确失败，可改用 Git Bash。WSL 环境变量传递遵循 `WSLENV`。

## 应用注入（BashOptions）

`coding_agent.core.tools` 导出 `BashOptions`、`create_bash_tool`、`create_local_bash_operations`；registry 的 `bash_options` 或应用 Config 的 `bash_options` 接入同一工厂。这不是新的模型参数或环境配置入口。

- `shell_path`：应用指定 Shell；优先于后端默认及普通配置，审批显示实际 Shell。
- `operations`：可替换的异步执行函数，接收 command/cwd、on_data、timeout、env、shell_path，返回 exit_code/timed_out；必须 await 字节回调以保留有界背压，并遵守超时/取消及上下文契约。这里只提供接口，没有 SSH/容器实现。
- `command_prefix`：前缀与原命令之间加换行，仅拼接一次。
- `spawn_hook`：同步、无副作用的上下文解析函数，接收并返回 command/cwd/env。只有应用显式声明 `spawn_hook_is_pure=True` 才允许调用；开发者负责纯度。不得在解析时启动进程或做外部写入。

原始和实际命令均检查安全规则。默认 ASK/DENY 不调用真正的执行后端；前缀或纯 hook 引入 ASK 时也暂停。审批 token 绑定会话、原参数、工作区、实际 command/cwd/shell、完整 env 的摘要及 operations 身份；批准落盘后直接使用已绑定上下文，不为执行再运行 hook。

## 安全规则

执行前检查命令规则，按 DENY、ASK、ALLOW 的优先级处理。直接使用 `npm i` 和 `npm install` 都归入 ASK。默认 ASK 返回 `requires_approval`，命令不会启动；DENY 始终拒绝。文件工具的路径检查与 Bash 的命令规则**不构成文件系统沙箱**：命令仍可能访问工作区之外的路径。审批流程见 [审批契约](approval.md)。
