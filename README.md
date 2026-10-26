# coding-agent

自研终端 coding agent。Python 3.13 + DeepSeek，直接操作本地仓库：读文件、改代码、跑命令，跑到测试变绿为止。

## 定位

投 Agent 开发岗的主力项目。面试深聊的是 agent runtime 的实现取舍，不是功能数量。所以本项目刻意不堆功能，只把内核做透。

## 目录职责

| 路径 | 职责 | 谁来写 |
| --- | --- | --- |
| `agent/loop.py` | agent 主循环、状态机、终止条件、无进展检测 | 必须自己写 |
| `agent/llm.py` | DeepSeek 流式封装、tool_calls 分片累积 | 必须自己写 |
| `agent/tools/` | 工具定义与执行（read / edit / bash / glob / grep） | 必须自己写 |
| `agent/context.py` | 上下文压缩（截断 / 摘要 / 检索召回） | 必须自己写 |
| `agent/safety.py` | 危险命令审批、路径白名单 | 必须自己写 |
| `agent/session.py` | session 持久化、崩溃恢复 | 必须自己写 |
| `agent/__main__.py` | CLI 入口、参数解析、渲染 | 可借 AI，审后接受 |
| `evals/` | 评测任务集与 runner | 必须自己写 |

判断标准只有一条：**这段代码将来会不会被问到「为什么」**。会，就自己写。

## 硬约束

- 不用 LangChain / LlamaIndex，agent loop 裸写
- 全异步：`asyncio` + `openai.AsyncClient`
- 终端渲染用 `prompt_toolkit` + `rich`，不自研
- 不上类型体操，`dataclass` + 少量 `Protocol` 就够
- 状态集中在一个 `AgentState` 结构体里，不散在十几个变量中

## 跑起来

```bash
cp .env.example .env        # 填 DEEPSEEK_API_KEY
uv sync
uv run python -m agent run "把 tests 里失败的用例修好"
uv run pytest
```

## 验收线

1. 在真实仓库里完成三类任务：修 bug / 加小功能 / 跨文件重构
2. `evals/` 一键复跑，输出通过率、平均步数、平均 token
3. 能现场回答五个追问：上下文怎么切、工具失败怎么恢复、怎么防死循环、怎么保证改对文件、成本怎么控

## 不做

IDE 插件、多模型路由、RAG 知识库、Web UI、并行子 agent（有余力再说）。

## 参考

架构参考 `earendil-works/pi`（TypeScript）里 `packages/agent` 与 `packages/coding-agent` 的分层。代码是独立 Python 实现，不逐行翻译。

简历与面试表述落在"我实现了什么"，不写"参考 Pi"。
