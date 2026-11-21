# Day 2：模型流适配与最小 Agent 闭环

> 历史阶段记录：正文状态与验收对应当时，当前范围与进度从 [文档导航](../../README.md) 查看。

## 目标与完成基线

在 Day 1 工具层基础上，实现 DeepSeek 流式适配、最小 Agent 主循环和 CLI 最终正文输出，并使用真实 API 验收。

阶段完成基线为 `30b50e4`，阶段末全量 **92 项测试通过、无跳过**。主循环和 CLI 已可运行任务；上下文截断、摘要、会话恢复与 evals 执行留待后续。

本页记录 Day 2 的历史验收。当前工作区可能已有 Day 3 的设计或待实现测试，其状态见 [Day 3 开发记录](day03-log.md)，不计入本页的 92 项基线。

## 模型适配与事件协议

实现位置：[deepseek.py](../../../src/agent_ai/deepseek.py)、[types.py](../../../src/agent_ai/types.py)。

`stream_chat(messages, tools, *, api_key, base_url, model)` 是异步生成器，返回 `AsyncIterator[StreamEvent]`。参数由应用注入，不读取环境变量或应用配置。

默认地址为 `https://api.deepseek.com`，默认模型和配置示例更新为 `deepseek-flash`。使用 OpenAI 异步 SDK，网络 timeout 为 60 秒，`max_retries=0`；客户端和响应流都通过异步上下文管理器释放。

| 事件 | 内容与时机 |
| --- | --- |
| `text_delta` | `text` 承载正文增量 |
| `reasoning_delta` | `text` 承载 reasoning 增量，与正文分别累积 |
| `tool_call` | 完整调用的 ID、index、函数名和 arguments 原文 |
| `usage` | 本次请求输入、输出 token 总量，至多一次 |
| `done` | 响应最后一个事件，携带原始 finish_reason |

`StreamEvent` 增加 `tool_call_id`、`tool_call_index` 和 `finish_reason`。适配器仅支持一个 assistant choice，内部按工具调用 index 累积 ID、函数名和参数分片；成功读完流且结束原因为 `tool_calls` 后，按 index 输出完整调用。

参数保留为 `tool_args_raw`，完整后由运行时解析。适配器检查调用身份是否完整、ID 是否重复，不执行工具。`done` 表示一次模型响应结束，任务是否完成由运行时和独立验收判断。

用量处理兼容结束分片携带 usage，以及独立空 choices 用量分片；不能在读到 finish_reason 时提前停止消费。用量缺失时不伪造零用量。请求异常、取消或缺少结束原因时不输出伪造的 done。

模型协议和官方文档核对依据见 [决策记录](../../design/decisions.md) 的 D8。

## 最小主循环

实现位置：[loop.py](../../../src/agent_core/loop.py)。

```text
初始任务
    -> 调用模型，收集正文、reasoning、工具调用和用量
    -> 消费完整响应并确认 done
    -> 保存 assistant 消息
    -> 逐个解析参数、执行工具、按 ID 回灌结果
    -> 下一轮模型，直到结束或触发限制
```

`run(task, *, stream, tools, max_steps=40, no_progress_limit=3)` 返回 `AgentState`。每一步代表一次模型请求尝试，模型和工具仍通过应用层注入。

参数先解析为 JSON 对象，再检查字段是否属于工具 Schema 的 properties；具体类型和取值由工具验证。未声明字段被拦截，也防止额外的 `workspace_root` 覆盖应用绑定。解析错误、未知工具和执行异常作为失败结果回传模型。

assistant 历史保留完整正文、reasoning、调用 ID、名称及参数原文；tool 结果使用对应 ID 回传。即使同一响应请求两次同名工具，也能准确配对。

| stop_reason | 语义 |
| --- | --- |
| `done` | 模型以 stop 正常结束，finished=True |
| `max_steps` | 模型请求次数达到上限 |
| `no_progress` | 连续相同动作或错误签名达到阈值 |
| `requires_approval` | 工具要求审批，停止后续执行 |
| `invalid_response` | 响应事件或调用身份不完整、不一致 |
| `model_<finish_reason>` | 如 model_length 等非正常模型结束 |
| `model_error:<异常类名>` | 请求或响应消费异常 |

每次实际工具执行后，成功时记录工具名和规范化参数，失败时记录错误内容。该检测是启发式判断。审批或无进展触发后，同批剩余调用不执行，但补齐明确的未执行结果，保持消息配对完整。取消向上传播。

**finished=True 表示模型正常结束，实际修改仍需文件检查和测试确认。** 主循环的设计取舍见 [决策记录](../../design/decisions.md) 的 D9。

## CLI 最终正文

实现位置：[render.py](../../../src/coding_agent/cli/render.py)。

CLI 输出停止原因、步数和 token 统计。正常结束且最后一条消息是无工具调用的 assistant 消息时，再显示其非空正文；不展示 reasoning 和中间工具消息。

正文关闭 Rich 的 markup、highlight 和 emoji 替换，保留 `[red]...[/red]`、`:smile:` 等字面内容。真实 CLI 测试验证正文原样显示。实时流式展示尚未接入。

退出码为：模型正常结束 0，运行未完成 1，配置缺失等已捕获错误 2。

## 真实验收与边界

主要测试位置：

- [模型事件结构](../../../tests/ai/test_types.py) 与 [真实模型流](../../../tests/ai/test_deepseek.py)。
- [真实主循环](../../../tests/coding_agent/test_loop_live.py) 与 [CLI](../../../tests/coding_agent/test_cli.py)。
- [公共 API 配置](../../../tests/conftest.py)：配置密钥时请求真实服务，未配置时跳过对应集成测试。本地参数和不可达端点测试仍会执行。

新增模型协议验收按用户要求不构造模拟响应；模型返回的事件原样进入主循环。92 项包含本地单元测试与真实集成测试。

已验收：

1. 正文、用量、正常结束及鉴权失败的异常传播。
2. 两个同名 read 调用的完整 JSON 参数、不同 ID 和结果回传。
3. 真实模型在临时工作区读取、修改并再次读取验证文件。
4. 步数上限、重复动作停止、工具失败回传、模型错误与 CLI 启动。
5. 同批先请求删除、后请求编辑时，以 requires_approval 停止；两个文件均不变，结果配对完整。
6. 缺参、错误类型、未知工具及额外 workspace_root 参数被拦截或回传错误，工作区外的测试标记没有进入历史。
7. 提前关闭流、取消主循环、主动关闭实际 HTTP 响应后，SDK 客户端及 HTTP 响应关闭，中断不伪造 done。
8. 空任务、非法步数和无进展阈值在请求前被拒绝；不可达端点使运行明确停止。

异常入参通过改变发给真实服务的工具声明触发，实际工具注册表保留原约束，没有改写模型返回事件。资源验收通过生成器帧观察实际 SDK 对象，重构资源管理时需同步调整测试观察路径。

不可达端点在当前验收环境返回 HTTP 500，测试接受 APIConnectionError 或 InternalServerError；这不代表穷尽所有网络失败分类。主动关闭真实 HTTP 响应也不代表覆盖所有服务端断流方式。

尚未专项覆盖：非法 JSON、非对象参数、重复调用 ID、缺少或重复 done、特定分片顺序及服务端 length 等异常结束。完整边界记录见 [决策记录](../../design/decisions.md) 的 D10。

## 提交与阶段验收

| 提交 | 内容 |
| --- | --- |
| `76226cc` | DeepSeek 流式适配与真实 API 验证 |
| `e70c5cc` | 最小 Agent 主循环与真实闭环验收 |
| `30b50e4` | CLI 最终正文、边界测试、文档和测试配置收尾 |

事件协议阶段全量 69 项通过；文本与鉴权真实验收后 71 项，多调用回传后 72 项，主循环后 77 项，新增 15 项边界用例后 92 项。收尾显式设置 `asyncio_default_fixture_loop_scope = "function"`，再次全量 92 项通过，原 pytest-asyncio 配置警告已消除。

```powershell
uv run --extra dev pytest -q
uv run python -m coding_agent run "任务描述"
uv run coding-agent run "任务描述" --workspace "工作区路径"
```

## 交给 Day 3

下一阶段从输入预算和上下文截断开始，先处理完整消息组，再接入运行时；摘要、会话恢复和 evals 后续实施。Day 2 的 run 每次新建状态，尚无历史恢复或上下文处理入口。

累计 tokens_in 记录多次请求的用量，不能作为下一次请求的上下文长度。截断要保留初始任务、system、完整工具请求与结果配对，以及所保留 assistant 的 reasoning。详细设计和待验收状态见 [Day 3 开发记录](day03-log.md)。
