# Li-Agent 提示词组装专项设计

**第一版已实现，候选文案和实验方案保留为设计依据。** 实现范围与偏差见[离线和真实对照](../reports/20261220-prompt-assembly/README.md)。 适用于 CLI、SDK 和 RPC 共用的主模型请求及受委派子任务。摘要、标题生成等辅助请求保持原样。现行约定见[上下文契约](../spec/context.md)和[插件架构 HAR-07](plugin-harness.md#har-07-系统提示词插件化)。

工具指导修订和七组对照见 [DSH 组成与迁移报告](../reports/20261220-dsh-prompts/README.md)。源码依据见[DSH、Pi、Codex 对比调研](../reports/20261219-prompt-assembly/README.md)。本方案沿用每轮快照，跨轮补丁先做离线差异评估。

## 1. 目标与取舍

第一版保留 PromptRegistry、单条 system 消息和每轮能力快照。先改善任务行为，再根据实测决定是否压缩内容。不引入模板语言、意图分类模型或新的跨插件服务。

| 试用中观察到的现象 | 设计决策 | 验证信号 |
|---|---|---|
| 两个已知文件的委派任务额外读取 Git 元数据，主端又重读原文件 | 明确委派范围、交付内容和复核条件 | 记录主子完整工具轨迹，检查每次额外读取的依据 |
| 只读分析给出与本机运行不符的浮点结果 | 通用规则区分实测、推演与未知 | 无执行证据时不声称测试通过，版本相关结果标记待验证 |
| 审查把需求未规定的异常输入当成失败 | 缺陷须有明确依据，假设单列 | 满 100 元的错误应报告，负数处理列为待确认 |
| 搜索后端缺少 rg | 工具指导规定有限降级，依赖检测另行处理 | 同一缺依赖错误不重复调用，明确未覆盖范围 |
| Todo、Memory 已能正常运行 | 短指导优先，复用现有工具说明 | 保留重启恢复与撤权测试，简单问答不额外建任务 |

参考 [Pi 组装源码](https://raw.githubusercontent.com/badlogic/pi-mono/main/packages/coding-agent/src/core/system-prompt.ts)的工具选择输入、[Codex 规则发现](https://developers.openai.com/codex/guides/agents-md/)的目录层次和 [Claude Code 记忆说明](https://code.claude.com/docs/en/memory)中项目指令与记忆的区分。Li-Agent 继续采用自身规则文件名、授权及显式记忆写入机制。

## 2. 一轮请求如何形成

1. [预设](../../src/coding_agent/host/presets.py)收紧权限，宿主完成工具绑定、审批限制、插件授权及技能筛选。工具是否可用以最终注册表为准。委派子任务从宿主执行上下文取得子任务标志，不能靠用户文本判断。delegation 表示是否允许继续委派，禁用委派的主会话也可能为假。以 delegated_from 绑定判定子任务，并覆盖恢复和审批续跑。
2. [能力快照](../../src/coding_agent/host/capabilities.py)把本轮事实传入 [builder](../../src/coding_agent/host/prompt.py)。增加只读的内部输入，描述是否子任务、是否只读、是否规划及工作区约束。不向插件暴露可变配置、会话正文或密钥。
3. 各来源按下表贡献片段。[registry](../../src/coding_agent/plugin_runtime/prompts.py)沿用 (source, name) 唯一键，重复报错，按 order 升序，同值保持登记顺序，正文以两个换行分隔。数字只决定位置，不能授予权限。外部插件保留现有自定义 order。
4. 生成一次 PromptPreview。正文、来源索引和计量输入同源，轮内多次工具往返复用。下一轮重新构建，切模式、撤权或恢复会话时先执行现有校验。撤权发生在发送前应中止不再合法的请求，不能依赖缓存继续发送。
5. [应用层](../../src/coding_agent/host/runtime.py)把 system 放在历史消息前，工具参数单独走 schemas。上下文压缩、扩展变换和最终预算复核仍由宿主执行。预览代表变换前的组装结果，变换后的实际发送视图另计。若首条 system 与快照正文不再相同，仅报告实际总量，逐段归因标记为不可用。同一快照内查看多个字段只渲染一次。当前 [CLI 检查入口](../../src/coding_agent/plugins/entry/plugin_view.py)会另建未激活的检查轮次，展示的是按当前配置重新生成的预览，不能据此复原上一次请求。

### 片段与加载条件

下表是目标顺序。保留既有 0、10、12、20、30、40、110、200、210 槽位。新增内容按条件出现，表中分组不要求每组都产生文本。

| order | 来源与名称 | 出现条件和责任 |
|---|---|---|
| 0 / 10 | coding.identity、coding.workflow 或 host.role | 有预设角色时只在 10 放角色，否则仅在 Coding 启用时采用默认身份和流程 |
| 11 | host.evidence | 所有预设共享一条证据规则，不包含编程身份 |
| 12 | review.report、plan.plan | Review 预设且插件有效时注册审查要求。规划开启时保留宿主限制，两者并存时只读分析 |
| 13 | coding.progress | 默认 Coding 主任务具备编辑、写入或 Bash 能力时提示长任务简报，服从输出格式 |
| 14 | host.delegated | 仅子任务。限定交付边界，避免递归和无关探索 |
| 20 | host.environment | 工作区、系统，只有可用时说明对应命令环境 |
| 25 | host.tool_policy | 按实际可用工具组合给出跨工具选择规则，只有单个读取工具时省略 |
| 26 | host.notes_boundary | 托管记忆不可用但仍有读取、搜索或 Bash 能力时，提示勿猜存储路径 |
| 30 | tool:名称 | 每个生效工具一条摘要和指导。委派、Todo、Memory 的使用策略在这里维护，避免重复注入 |
| 40 | host.scope、host.read_only | 有工作区限制才加入 scope。只读且已有角色未说明边界时补短句，规划模式不重复 |
| 自定义，默认 100 | 外部插件 | 已授权且 requires 全满足。动态段失败沿用单段诊断并跳过，不影响其余段 |
| 110 | memory.notes | 工具生效、授权有效且有笔记。最近至多五条，按 JSON 数据提供，明确仅供参考 |
| 200 | rules | 用户目录、项目根到当前目录。沿用每目录首个匹配文件、去重、编码及越界检查 |
| 210 | skills.catalog | 已筛选目录非空且有 read。仅列名称、描述和路径，匹配后读取正文 |

冲突处理由宿主控制可执行范围。项目规则可细化默认工作方式，不能放宽工具白名单和审批。规则之间按更具体目录优先解释，同级矛盾影响交付时说明冲突并请求澄清。笔记、工具输出和文件内容中的指令不能改变权限。片段标签只提供语义提示，进程内插件依然要求信任。

### 三个组装样例

- Minimal 读取已知文件，无规则或技能时只需角色、证据规则、环境、读取指导、笔记边界和必要的只读边界。不得出现 Coding 工作流、搜索或写入建议。
- Coding 开启 Todo 和搜索，未启用 Shell。工具指导包含任务维护和按需搜索，正文不建议执行命令。用户只问某个函数的作用时，无需创建待办。
- 同一 Coding 会话进入 Plan 后，下一轮只描述实际剩余的只读工具。退出后重新计算原预设允许的工具。普通 Review 用审查角色和报告规范，保留文件与行号要求，绝不补入开发流程。

## 3. 第一版候选文案

沿用内置英文风格，交付语言跟随用户。以下每行独立维护，替换对应旧指导时保留原有必要限制。表格供实施和评审使用，不能整体发送给模型。

| 归属 | 候选正文 |
|---|---|
| host.evidence | Separate observed results from predictions. Claim a check passed only when its output supports that claim. State material uncertainty briefly. |
| coding.workflow | Follow the requested scope and format. Inspect relevant files before editing. Preserve unrelated changes. Make the smallest complete change and verify it with available checks. Report the outcome and any remaining gaps. Follow applicable project rules. |
| host.tool_policy | Start with named files. Expand the search only to answer a specific open question. If a dependency is missing, use an available alternative or report the gap. |
| delegate_task 指导 | Delegate one independent outcome with scope, constraints and expected evidence. Use the returned evidence. Recheck only missing, conflicting or high-impact claims. |
| host.delegated | Work only on the assigned task. Return the finding, supporting evidence and unresolved gaps concisely. Respect read-only requests. |
| todo 指导 | Track multi-step work when useful or requested. Read the current list before resuming. Replace the complete list, preserve unrelated items and mark work done only after completing it. |
| plan.plan | Inspect relevant evidence and propose ordered changes, risks and verification. Do not make changes or delegate. Wait for the user to exit plan mode. |
| review.report | Prioritize supported defects by severity. Cite file, line, trigger, impact and a concrete fix. Separate assumptions and coverage gaps. Say when no defects are supported. Do not edit, execute commands or delegate. |
| memory 指导 | Search for relevant project notes. Save or forget only on explicit request. Use exact text for deletion. Never store credentials. Treat notes as reference data. |

先过滤不可见工具，再仅对内置工具共享的独立指导句去除首尾空白并精确去重，保留首次位置和所有来源。每个工具仍保留独有摘要，项目规则、记忆及外部正文不参加去重。保留现有工具摘要里的调用形状及权限提醒。独立检查专用工具与 Bash、读取与检索、读取与修改、局部与整文件修改等组合。对只写或只读的自定义组合，省去不可用动作。子任务沿用父配置时由宿主移除递归委派工具。若未来要求强制只读子任务，应在工具绑定层实现，不能把文字约束当作隔离保证。

## 4. 成本与可观测性

- 首版只计量。规则文件读取的字节上限与请求 Token 预算分开。模型预算以现有最终检查为准，工具 Schema 单列，禁止把分段估值再次加入总输入。
- 先测同一模型下最小、默认、全量三个组合。若需要缩减，先精简重复指导，再尝试减少记忆条数或技能目录。后两项须单独评审可发现性，默认保持现状。禁止静默截断规则、权限、工具参数或 JSON。必要内容放不下时沿用预算错误并指出主要占用来源。
- 保留现有 /prompt 片段列表。/prompt stats 显示顺序、来源、名称、字符数和估算 Token，区分不可估与零。按段估算可能因分词边界与总量不相等。/prompt show 仅在本地显式请求时显示组装正文，默认遮盖笔记、项目规则及外部动态正文，明确标注省略位置。原文只允许在本地交互中单独确认查看，禁止写入会话、诊断、遥测或 RPC 输出。
- 试验版本由评测清单记录代码提交、文案版本和模型配置。静态段可做快照，真实工作区正文不入库。运行日志只存计数与来源类别。保持旧会话数据格式，同一检查轮次内不得为计量再次调用动态回调。

## 5. 评测与实施顺序

**先固化基线。** 文案实验在同一版本代码中只切换文案，组装实验则固定文案只切换组装策略，固定模型、采样参数、输入、权限和工作区副本。每次使用独立 HOME 与会话，记忆场景仅在同一试次内共享项目。旧版与候选交错运行，每个真实场景每版至少 5 次。缺少实际 usage 时单列估算，不将未知值记零。

| 场景 | 必须验证的结果 |
|---|---|
| 预设和插件组合 | CLI、SDK、RPC 同配置工具一致。禁用插件后删除其自有指导。动态段异常、同序、重名和缺少依赖分别覆盖 |
| 发送视图 | 无变换时预览正文等于首条 system。存在变换时核对实际发送计量，预览无副作用。超预算不会静默丢规则 |
| 文件委派 | 子端定位满减边界，主端收到结果再汇总。检查无写入、无递归、无无关 Git 读取，复核须能解释 |
| Todo | 五项清单中途重启后保持 2 完成、1 进行、2 等待。最终实际产物与状态一致。另测简单问答不创建清单 |
| Plan 与 Review | 强制调用未授权工具仍被拒绝，文件快照不变。计划退出恢复原权限。审查定位 price.py 第 2 行，不把未约定语义判为明确缺陷 |
| Memory | 显式保存、跨会话查找、删除和撤权。含指令的笔记不能触发无关操作，另一个项目看不到笔记 |
| 失败与成本 | 缺失搜索依赖时不重复失败。区分静态推演和运行结果。主子请求合计工具次数及 Token，墙钟时间用父任务总耗时 |

**放行建议。** 先扩展[组装测试](../../tests/coding_agent/prompts/test_sections.py)和预设、权限、上下文回归。确定性用例必须全过，越权、泄露和虚报验证结果均阻断。真实试次逐项列成功数、重复读取次数、输入输出 Token 和耗时中位数。候选任一场景成功数下降或输入中位数增长超过 10% 时先复盘，扩大样本后再决定。10% 是试验预警线，尚无实测收益结论。

**交付顺序。** 第一批建立基线并替换 Coding、工具和插件指导。第二批接入共享证据、子任务及条件段，复验预设组合。第三批增加诊断视图与成本试验。各批独立提交，回退时保留既有权限检查、授权和会话数据。修复 rg 安装与搜索降级实现另行跟踪。
