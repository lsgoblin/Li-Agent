# 决策记录

每个非平凡决策在这里留两条：**决定了什么**、**为什么**。
面试时被追问设计取舍，答案就在这。事后补记基本想不起来，所以当场写。

---

## D1 用 Python 而不是 TypeScript

工期紧、没有构建链负担、Agent 岗 JD 里 Python 出现频率更高，评测脚本还能直接用 pytest。
代价是 CLI 交互生态弱于 TS，用 `prompt_toolkit` + `rich` 补上。

## D2 不用 LangChain / LlamaIndex

agent loop 自己写，`openai` SDK 裸调。两层原因：
框架把循环包住了，面试深聊就断了；另外要自己控上下文压缩和工具调度，框架给的抽象反而是阻力。

## D3 edit 工具用 old_string / new_string，不用行号

模型给的行号几乎总是偏的，改一次代码全变。精确匹配 + 要求唯一出现，
匹配失败时返回最相似的片段让模型自救。

## D4 状态集中在一个 AgentState

上下文压缩、崩溃恢复、token 统计都需要完整的状态快照。
状态散在多个模块里，这三个功能最后一定做不好。

## D5 压缩先截断，摘要后做

先做摘要会把关键报错吃掉，这是最典型的失忆原因。
截断只要 20 行逻辑，能立刻兜住上下文溢出。

## D6 工具先三个：read / edit / bash

工具越少，评测里工具选错的可能性越低，问题也越好定位。
等评测暴露"模型总在手动搜索"再加 grep。

---

## D7 使用 src 布局，分离模型、运行时和编程应用

- **决定**：源码分为 `agent_ai`、`agent_core`、`coding_agent` 三个 Python 包，共用一个 `pyproject.toml`，采用 setuptools 打包。CLI 入口改为 `python -m coding_agent`，并提供 `coding-agent` 命令。
- **备选**：继续平铺在 `agent/`；或为三个模块各建一份独立项目配置。
- **为什么选它**：明确依赖方向，模型与运行时不再导入应用配置；通用工具注册表不再导入具体编程工具。应用层负责组装，CLI 与后续评测可以复用同一个任务入口。
- **代价 / 已知限制**：开发前需要安装项目以导入 `src` 中的包；旧导入路径和启动命令需要迁移。安全策略、上下文和会话仍待实现，届时在应用层接入。

---

## D8 模型流输出完整工具调用，保留身份、reasoning 和结束原因

- **决定**：保留单个 `StreamEvent` 数据类，增加 `reasoning_delta` 事件，以及 `tool_call_id`、`tool_call_index` 和 `finish_reason` 字段。`text` 按事件种类承载正文或 reasoning，二者分别累积；`Usage` 继续只记录输入和输出 token 总量。
- **工具调用**：适配器仅支持单个 assistant choice。内部按工具调用 index 累积 id、函数名和 arguments；成功读完流且结束原因为 `tool_calls` 后，按 index 顺序输出完整调用。index 用于拼接和排序，id 用于后续 tool 消息的 `tool_call_id` 配对，不能用工具名代替 id。
- **参数边界**：`tool_args_raw` 保留拼接后的原文，不保证一定是合法 JSON。运行时在完整响应确认结束后统一解析参数，验证其为对象，再调度工具；解析或参数校验失败按该调用的 id 回传失败结果。适配器不执行工具。
- **结束语义**：`done` 是单次模型响应最后且唯一的结束事件，携带原始 `finish_reason`。`stop` 是自然结束，`tool_calls` 表示请求工具；`length`、过滤、资源不足等原因保留供运行时判断，不表示任务成功。异常、取消或流结束却缺少结束原因时不发 `done`；运行时不得执行未确认结束的调用。
- **用量**：请求 `include_usage`，输出至多一次请求总用量，缺失时不伪造零用量。兼容用量与结束原因同片、独立空 `choices` 用量分片两种输入；不能在读到 `finish_reason` 时立即停止消费流。
- **reasoning**：单独累积和保留，不拼入正文。后续运行时按当前官方要求，在带工具的思考模式请求中完整回传历史 `reasoning_content`；展示策略由 CLI 决定。
- **备选与取舍**：向运行时暴露每个工具参数分片，或为各类事件分别定义数据类。当前适配器内部完成拼接，一个数据类足够；字段的按事件必填约束由适配器保证，本步不增加运行时数据类校验。
- **依据**：2026-10-29 核对 [Chat Completions API](https://api-docs.deepseek.com/api/create-chat-completion/)、[Thinking Mode](https://api-docs.deepseek.com/guides/thinking_mode/) 和 [更新记录](https://api-docs.deepseek.com/updates/)。当前文档将用量放在最后的结束分片中；空 `choices` 用量分片作为兼容情况保留。旧默认模型名 `deepseek-chat` 已被官方公告停用，默认模型和配置示例现采用 `deepseek-flash`。
- **验收范围**：2026-10-29 实际代码全量 72 项测试通过，包含真实文本与用量、鉴权失败，以及两个 `read` 调用和结果按 ID 回传。按用户要求使用真实 API 测试，不构造模拟模型流；取消、意外断流及特定分片顺序尚未做专项真实验证。结果回传仍由测试代码串联，Agent 主循环尚未实现。

---

## 模板

### D{n} 标题

- **决定**：
- **备选**：
- **为什么选它**：
- **代价 / 已知限制**：
