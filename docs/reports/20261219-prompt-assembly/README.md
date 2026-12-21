# 提示词组装源码调研

**建议保留 Li-Agent 每轮一份提示词快照。先解决工具指导重复、子任务身份不明和预览口径混淆，再评估跨轮增量更新。** 当前没有证据证明更换会话格式能减少模型费用。

## 样本与边界

| 项目 | 源码版本 | 核查范围 |
|---|---|---|
| DeepSeek Harness | [9e7a095561](https://github.com/deepseek-ai/deepseek-harness/tree/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b) | 本地 Projects/deepseek-harness，组装服务、插件、运行循环、会话更新与测试 |
| Pi | [db59616a6f](https://github.com/earendil-works/pi/tree/db59616a6ff116e36e8d43dd711b887f04769428) | 本地 Projects/pi-agent，工具选择、规则、片段差异、扩展覆盖与测试 |
| Codex | [8aedba0c4f](https://github.com/openai/codex/tree/8aedba0c4f5e0f52abb8e49388d9cc8b1f84ec1e) | 通过 GitHub API 读取固定提交的 Rust 会话及 Responses 请求相关文件 |
| Li-Agent | 本地 HEAD 21f5988 加工作区未提交修改 | 检查运行时、提示词、请求、计量和现有测试 |

本次是静态源码调查。未运行上游项目、复测模型或测量服务端缓存。以下源码链接固定到调研版本，Li-Agent 使用仓库相对路径。Claude Code 未纳入源码对比。

## 一、DSH 如何处理插件动态变化

**从一次模型调用看生命周期。** [agent.ts L296](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L296) 以选定模型和工具步骤创建 assembly。[请求循环 L431–446](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/agent-loop/src/agent.ts#L431-L446) 每次尝试刷新运行信息，将应生效的系统消息写入会话。组装、刷新、写入是三个不同时间点。

| 环节 | 源码行为 | 对 Li-Agent 的启发 |
|---|---|---|
| 注册 | [PromptSection L65–100](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/system-prompt/src/index.ts#L65-L100) 同名片段优先选最近作用域，同层后注册者优先。按 order 再按名称排。支持不插值的原文 | 保留本项目来源与名称联合去重，避免插件间同名覆盖。不要改变同序时的登记顺序 |
| 组装 | [assemble L695–833](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/system-prompt/src/index.ts#L695-L833) 将工具声明与可变展示内容分离。中间件处理片段、上下文和变量，完整提示覆盖在处理后重新生效。无会话时不生成会话写入 | 调试预览不能改变会话。工具授权仍归宿主 |
| 刷新 | [refreshContext L653–681](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/system-prompt/src/index.ts#L653-L681) 重新求值已接纳且仍注册的运行信息，保留先前选定的系统段、工具、变量，不重跑组装中间件 | 只对确实会在同轮变化的事实引入刷新，避免每步重扫项目规则 |
| 提交 | [admission.ts L88–139](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/system-prompt/src/admission.ts#L88-L139) 比较已提交片段和候选内容，区分追加、替换、退役和压缩后重建。[重试 L837–840](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/system-prompt/src/index.ts#L837-L840) 在无需重建时不重复写入 | 生成过预览不能视为模型已收到。若以后增量发送，必须先定义中断、重试、恢复语义 |

两个真实插件说明了分类标准。[进度汇报](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/context/progress-updates/src/index.ts#L16)注册行为指令。[工作目录](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/context/working-directory-context/src/index.ts#L49-L55)注册运行事实并关闭插值。Li-Agent 可先按来源区分规则、事实和笔记，保留单条 system 渲染。

**容易误读的地方。** [事件定义 L28–37](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/system-prompt/src/index.ts#L28-L37)明确区分三件事。中间件省略旧段会保留旧指令，空文本撤回指令，注销注册会退役。若直接照搬增量逻辑，禁用插件时仅从列表过滤可能留下旧指导。可参考[测试 L249 起](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/core/system-prompt/tests/admission.spec.ts#L249)中未提交更新和注销后不再调用提供者的断言。

## 二、Pi 如何保持工具说明与模型可见能力一致

1. [AgentSession L1850–1895](https://github.com/earendil-works/pi/blob/db59616a6ff116e36e8d43dd711b887f04769428/packages/coding-agent/src/core/agent-session.ts#L1850-L1895) 先收集资源、技能、工具短说明和指导。准备请求时重新应用工具选择，取最新隐藏声明与模型，再构建片段。早期收集的配置并非最终列表。
2. [buildRules L101–135](https://github.com/earendil-works/pi/blob/db59616a6ff116e36e8d43dd711b887f04769428/packages/coding-agent/src/core/system-prompt.ts#L101-L135) 去掉首尾空白并按文本首次出现去重。仅在有 Shell 且 grep、find、ls 均不可见时添加相应文件操作建议。这里只做精确去重，没有语义判断。
3. [buildSystemPromptSections L159–211](https://github.com/earendil-works/pi/blob/db59616a6ff116e36e8d43dd711b887f04769428/packages/coding-agent/src/core/system-prompt.ts#L159-L211) 隐藏工具不进入直接工具清单和指导。技能可以通过间接读取能力保留。替换默认前言会跳过默认工具段、规则和文档，但仍可附加项目上下文等。Li-Agent 没有相同的间接读取契约，仍应要求实际存在 read。
4. [diffSystemPromptSections L237 起](https://github.com/earendil-works/pi/blob/db59616a6ff116e36e8d43dd711b887f04769428/packages/coding-agent/src/core/system-prompt.ts#L237) 新增或变化写入新值，删除写 null，不变不发补丁。[强制覆盖 L1931 起](https://github.com/earendil-works/pi/blob/db59616a6ff116e36e8d43dd711b887f04769428/packages/coding-agent/src/core/agent-session.ts#L1931) 在请求副本合并系统消息，历史保留结构化表示。可参考[恢复、换模型、仅重排和覆盖测试](https://github.com/earendil-works/pi/blob/db59616a6ff116e36e8d43dd711b887f04769428/packages/coding-agent/test/system-prompt-updates.test.ts#L28)。

**最容易迁移的是规则去重。** 只在内置工具的短指导集合中去重，保留首次位置和全部贡献来源。两个工具共享一句指导时，禁用其中一个后应保留另一个的指导。不要对项目规则、记忆或插件全文做字符串去重。

## 三、Codex 如何区分历史内容与发送内容

- [session/mod.rs L1101–1105](https://github.com/openai/codex/blob/8aedba0c4f5e0f52abb8e49388d9cc8b1f84ec1e/codex-rs/core/src/session/mod.rs#L1101-L1105) 基础指令依次取显式配置、会话历史和模型默认值。[L1944–1974](https://github.com/openai/codex/blob/8aedba0c4f5e0f52abb8e49388d9cc8b1f84ec1e/codex-rs/core/src/session/mod.rs#L1944-L1974) 在特定来源及配置条件下，仅从请求副本去掉不可用的 update_plan 指导，保留可继承的原文。
- [Prompt 结构 L24–50](https://github.com/openai/codex/blob/8aedba0c4f5e0f52abb8e49388d9cc8b1f84ec1e/codex-rs/core/src/client_common.rs#L24-L50) 分开传递输入、工具、基础指令与输出约束。[turn.rs L2064–2094](https://github.com/openai/codex/blob/8aedba0c4f5e0f52abb8e49388d9cc8b1f84ec1e/codex-rs/core/src/session/turn.rs#L2064-L2094) 增量窗口可由历史携带声明，托管搜索仍有顶层配置例外。
- [client.rs L1440–1450](https://github.com/openai/codex/blob/8aedba0c4f5e0f52abb8e49388d9cc8b1f84ec1e/codex-rs/core/src/client.rs#L1440-L1450) 此 Responses 路径将非空基础指令转换成前置输入片段。仅凭内部 Prompt 字段无法判断最终请求形态。该结论限于所查路径。

## 四、对 Li-Agent 的具体修订

| 当前源码证据 | 具体决定与回归用例 |
|---|---|
| [runtime.py](../../../src/coding_agent/harness/runtime.py#L34) 的 delegation 表示允许继续委派，还会受 scoped 限制。[app.py](../../../src/coding_agent/app.py#L127) 可查真实父会话绑定 | P0 单独传递子任务身份。普通禁委派会话和子会话都可能没有 delegate_task，只有后者应收到子任务指导。验证新建、恢复、审批续跑和预览 |
| [builder.py](../../../src/coding_agent/prompts/builder.py#L21) 用预设角色替换默认 Coding 指令，逐个拼接工具说明 | P0 共享证据规则独立于角色。按最终工具表收集指导，再去重。Minimal 不能出现写入建议，Review 不应把缺少负数约定列为确定缺陷 |
| [app.py](../../../src/coding_agent/app.py#L170) 先读快照后变换请求。[context.py](../../../src/coding_agent/core/context.py#L176) 仅在首条正文精确匹配时拆分原片段 | P0 变换改写 system 时标记无法逐段对应，保留实际 system 总量，不按原比例虚分。只修改用户消息时仍可拆分 |
| [plugin_view.py](../../../src/coding_agent/cli/plugin_view.py#L119) 单独建立未激活检查轮次 | P1 在预览注明当前配置及变换前口径。检查命令不应提交状态，不能声称复原上一次请求 |
| [registry.py](../../../src/coding_agent/prompts/registry.py) 保留有序来源和正文，无跨轮补丁回放 | P2 先离线比较两轮片段差异，只输出新增、移除、变化的名称和计数。只有服务端 usage 对照支持收益且重试、压缩、撤权、分叉均可验证，才另立协议设计 |

### 建议先做的对照实验

固定相同模型、工作区副本和工具集合。A 为当前实现，B 只换指导文案，C 在 B 上加入按可见能力过滤与去重。每组分别运行两文件委派、禁用 Shell 的 Todo、Plan 开关、Review 满减审查和 Memory 撤权。每场景每组先跑 5 次，记录逐例正确性、无关工具次数、各请求实际输入输出、缓存命中及主任务总时长。主子请求 Token 合计，耗时避免重复累计。缺失 usage 单列。离线快照只能证明文本和顺序改变，不能替代实际费用对照。

**暂缓事项。** 不新增全量覆盖接口、不让插件重写授权后的工具声明、不把系统正文持久化到调试日志。缺少 rg 是运行环境问题，提示词只能指导工具失败后的处理。
