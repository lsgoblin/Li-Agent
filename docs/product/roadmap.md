# Li-Agent 产品路线与任务进度

Li-Agent 是用 Python 实现的终端编程 Agent。查看[按功能编号追踪的任务](#task-ledger)、[五模块集成计划](#feature-plan)、[三层架构与插件化重构](#harness-refactor)、[独立插件迁移](#plugin-migration)或[第三阶段最小宿主规划](#minimal-host)。各项交付的版本和验证范围见[阶段记录](../README.md#3-阶段历史)。

本文件承担跨日期任务总表的职责：查已完成任务编号、剩余任务、交付顺序及验收记录；功能状态与统计见 [功能清单](features.md)。按日期的具体执行安排、状态、临时新增和完成情况见 [每日任务台账](../tasks/README.md)，当前首份为 [20261109-tasks.md](../tasks/20261109-tasks.md)。不另建重复的全量 task.md。

## 1. 文档职责与编号规则

- [功能清单](features.md)：定义产品功能、功能状态、优先级、依赖与最小验收目标。
- 本路线图：按相同功能编号汇总进度，并拆出可追踪的交付任务。
- [每日任务](../tasks/README.md)：每天开工创建或续写 `YYYYMMDD-tasks.md`，引用本表任务编号，记录当日范围、状态、临时变更及跨日接续，不设置工时字段。
- [阶段记录](../README.md#3-阶段历史)：保留实现过程和当时的验收结果；[产品说明书](manual.md) 说明当前如何使用。

功能编号沿用 `UI-01`、`MOD-01` 等。任务编号在其后增加序号，例如 `MOD-01.1`；子任务属于该功能，不计为新增产品功能。已有交付按实际范围补登记，不假定每个子任务都对应一个独立 commit。编号分配后保留，不因调整顺序而重编号。

功能状态只在 [功能清单](features.md) 维护，本文不重复状态与统计。已完成任务只表示该子任务的范围已交付；剩余任务区分**待实施**与**待核验**：后者表示证据不足，需要核对、验收及处理发现的差异，不能直接推断代码尚未实现。

## 2. 状态与统计

功能状态、模块统计与完成结论只在 [功能清单](features.md) 维护；本文不重复数字，避免两处口径不一致。

## 3. 阶段记录

五个阶段的划分与当时交付范围见 [文档导航的阶段历史](../README.md#3-阶段历史)；当前状态以功能清单为准，本文不重复阶段结论。

<a id="task-ledger"></a>

## 4. 按功能编号追踪任务

每行对应功能清单的一项。已完成列给出**完成任务编号、实际交付和记录**；剩余列给出**待办编号及范围**。“—”表示按当前功能状态未登记剩余任务，不表示与 Pi 所有边界行为等价。

### 4.1 终端交互

| 功能编号 | 已完成任务及记录 | 剩余任务 |
| --- | --- | --- |
| UI-01 | **UI-01.1**：chat 持续输入和追问；[Day 5](../history/archive/day05-log.md)。**UI-01.2** 立体欢迎页接入 `chat`，见 [首次接入记录](../history/log-20261211-chat-welcome.md)。**UI-01.3** 增加启动工作区与模型选择，对话保留字标，见 [选择与绑定验收](../history/log-20261211-chat-startup.md) | — **UI-01.4** 发布入口、终端分流、版本、帮助、补全与更新来源检查，见[CLI 验收](../history/log-20261223-cli-release.md)。 |
| UI-02 | **UI-02.1**：Enter 提交、Ctrl+J 换行与输入历史；[Day 5](../history/archive/day05-log.md) | — |
| UI-03 | **UI-03.1**：run / resume / chat 实时正文，最终正文不重复展示；[Day 5](../history/archive/day05-log.md)。**UI-03.3** 全屏查看历史、双栏焦点与宽窄屏切换。[验收记录](../history/log-20261212-chat-sidebar.md) | **UI-03.2** 已实现并获审核：Rich Markdown 正文、thinking 弱化独立区域、同区域流式定稿；真实 API/PTY 和适用检查见 [任务 20261111-08～11](../tasks/20261111-tasks.md#20261111-11)。独立窗口视觉/缩放、真实 reasoning 未覆盖，不称全边界验收完成 |
| UI-04 | **UI-04.1**：工具开始/结束、耗时、结果摘要和详情参数；[Day 5](../history/archive/day05-log.md)。**UI-04.4** 单次编辑的可折叠 Diff 和键盘浏览。[Issue #4](https://github.com/lsgoblin/Li-Agent/issues/4) · [验收记录](../history/log-20261211-edit-diff.md)。**UI-04.5** 全屏工具时间线、固定指标及主请求上下文构成。[验收记录](../history/log-20261212-chat-sidebar.md)。**UI-04.6** 普通与全屏 chat 的工具卡片支持双击标题展开和收起，普通模式通过 F7 浏览交互历史。[Issue #7](https://github.com/lsgoblin/Li-Agent/issues/7) · [验收记录](../history/log-20261212-tool-card-history.md) | **UI-04.2** 已交付并获审核：状态、模型/工作区/会话、已记录用量与本次耗时/TPS；Windows PTY、自动输入及回归见 [Day 9](../history/archive/day09-log.md)，独立终端缩放视觉检查尚未覆盖。**UI-04.3** 已实现并获审核：独立工具背景块、状态/内容/耗时分层、原位更新及 chat 最近工具 Ctrl+O 展开/收起，宽度/行数缩略与完整返回保留；自动检查/真实 PTY 见 [任务 20261111-08～11](../tasks/20261111-tasks.md#20261111-11)，独立窗口视觉仍未覆盖 |
| UI-05 | **UI-05.1**：帮助、退出、新建、会话信息和打开等内置命令；[Day 5](../history/archive/day05-log.md)、[Day 7](../history/archive/day07-log.md) | **UI-05.2** 已实现并验证、已获审核：斜杠自动筛选菜单、命令说明及键盘补全；只列已实现命令，见 [20261111 台账](../tasks/20261111-tasks.md)；后续命令随对应功能接入 |
| UI-06 | — | **UI-06.1** 待实施：@文件、路径补全、外部编辑器、粘贴资源及 ! / !!；图片入口依赖 MOD-05.1 |

### 4.2 Agent 运行与用户控制

| 功能编号 | 已完成任务及记录 | 剩余任务 |
| --- | --- | --- |
| RUN-01 | [长任务、变参失败与交付核对](../history/log-20261226-runtime-checks.md)。[多工具失败与截图重试回归](../history/log-20261221-beta-vision.md#截图路径与重复失败)。[持续运行验收样例](../history/log-20261216-p1.md)。**RUN-01.1**：模型、工具、回灌与停止的单次循环；[Day 2](../history/archive/day02-log.md)。**RUN-01.2** 默认不限步数，显式设置上限后可从保存进度接续。[Issue #8](https://github.com/lsgoblin/Li-Agent/issues/8) · [验收记录](../history/log-20261212-default-unlimited-steps.md) · [收敛提示与浏览器验收](../history/log-20261214-convergence-browser.md) | 实际编程长任务的对照评估 |
| RUN-02 | **RUN-02.1**：共享应用入口、多轮提交与保存后追问；[Day 5](../history/archive/day05-log.md) | — |
| RUN-03 | **RUN-03.1**：正文/reasoning、工具开始/结束、轮次与运行结束通知；[Day 5](../history/archive/day05-log.md)、[事件协议](../spec/runtime-events.md) | **RUN-03.2** 已实现并获审核（本机范围）：工具中途更新事件及关联、顺序和结束语义；与 TOOL-06.2 联合验收 |
| RUN-04 | **RUN-04.1**：Ctrl+C 清理模型、子进程与在途操作后返回输入；[Day 5](../history/archive/day05-log.md) | — |
| RUN-05 | **RUN-05.1**：安全批次边界方向调整、结束后处理后续消息、取回未消费输入；[Day 7](../history/archive/day07-log.md) | — |
| RUN-06 | [分片诊断与中断恢复](../history/log-20261216-p1.md)。**RUN-06.1**：识别模型错误并停止；[Day 2](../history/archive/day02-log.md) | **RUN-06.2** 暂时性错误有限重试、等待提示与中止已通过本地回环验证，未重放已完成工具 |
| RUN-07 | **RUN-07.1**：顺序执行完整工具批次；[Day 2](../history/archive/day02-log.md) | **RUN-07.2** 待实施：可并行工具调度，明确冲突、顺序、失败、取消及日志边界 |

### 4.3 编程工具

| 功能编号 | 已完成任务及记录 | 剩余任务 |
| --- | --- | --- |
| TOOL-01 | **TOOL-01.1**：文本 read、范围、行号、截断及路径检查；[Day 1](../history/archive/day01-log.md) | —；图片由 MOD-05.1 单独追踪 |
| TOOL-02 | **TOOL-02.1**：精确匹配 edit 与安全写入；[Day 1](../history/archive/day01-log.md) | — |
| TOOL-03 | **TOOL-03.1**：write 创建/覆盖文件及父目录、安全替换和取消收尾；[Day 6](../history/archive/day06-log.md)，`838200a` | — |
| TOOL-04 | [默认超时、进程清理与历史审批](../history/log-20261226-runtime-checks.md)。**TOOL-04.1**：Bash 语义、shell 配置、自动查找和缺失提示；[Day 6](../history/archive/day06-log.md)，`01b4aa8` | — |
| TOOL-05 | **TOOL-05.1**：可选 grep / find / ls 及结果边界；[Day 6](../history/archive/day06-log.md)，`12b4ccb` | — |
| TOOL-06 | [长日志与重复读取](../history/log-20261216-p1.md)。**TOOL-06.1**：有界头尾输出、UTF-8 优先与回退、超时/取消清理；[Day 1](../history/archive/day01-log.md)、[Day 6](../history/archive/day06-log.md) | **TOOL-06.2** 已实现并获审核（本机范围）：执行中持续输出、有界展示及取消收尾；依赖 RUN-03.2 |

<a id="web-tasks"></a>

#### 可选网页工具

沿用现有 Plugin Runtime，独立注册和授权。任务顺序及[本地联验记录](../history/log-20261221-web-plugins.md)如下。

| 任务编号 | 交付与证据 | 待核验 |
| --- | --- | --- |
| WEB-01～04 | 01 宿主网络权限，02 外部内容边界，03 预算与展示，04 [运行时回归](../../tests/coding_agent/web/test_runtime.py)、端到端与[配置说明](manual.md#web-plugins) | 真实模型工具选择与注入抵抗效果 |
| WF-01～08 | 01 启停，02 HTTP(S)，03 正文，04 Markdown，05 截断，06 超时与重试，07 缓存，08 PDF。[抓取测试](../../tests/coding_agent/web/test_fetch.py) | 公网站点与复杂文档兼容性 |
| WS-01～08 | 01 启停，02 Provider，03 DuckDuckGo，04 结果规范化，05 并发，06 去重排序，07 引用，08 Tavily 与 DeepSeek。[搜索测试](../../tests/coding_agent/web/test_search.py) | 实际搜索服务、限流与凭据有效性 |
| BR-01～12 | 01 依赖，02 启停，03 会话资源，04 导航，05 快照，06 引用，07 操作，08 截图，09 标签页，10 诊断，11 启动模式，12 显式 Attach。[浏览器测试](../../tests/coding_agent/web/test_browser.py)、[BR-08 真实模型截图读数](../reports/20261221-vision/README.md) | 有头真实窗口、Windows |

### 4.4 项目上下文与配置

| 功能编号 | 已完成任务及记录 | 剩余任务 |
| --- | --- | --- |
| CTX-01 | [HAR-07、BPL-01 插件开放项与工具选择核查](../history/log-20261221-beta-vision.md)，真实选择质量待验。**CTX-01.1**：统一组装职责、工具、工作区与实际环境并计入输入预算；[Day 6](../history/archive/day06-log.md)，`be5f01e`，[HAR-07 按工具及子任务身份组装并核对变换后归因](../reports/20261220-prompt-assembly/README.md)，[专用工具选择与笔记边界](../reports/20261220-dsh-prompts/README.md) | — |
| CTX-02 | **CTX-02.1**：用户/项目规则发现、Git 范围、层级及 .AGENTS.md 兼容；[Day 6](../history/archive/day06-log.md)，`be5f01e` | — |
| CTX-03 | **CTX-03.1**：Config、环境变量及 .env 配置；通用 AGENT_* 配置已提交 dc67532；随后移除旧配置与默认值（改动已获审核）；[配置说明](manual.md#3-配置参考)。**CTX-03.2** 用户与受信项目的运行配置、优先级及作用域见[配置契约](../spec/context.md) | 新增插件的独立配置见 HAR-10 **CTX-03.3** 初始化、离线诊断和用户默认模型管理，见[CLI 验收](../history/log-20261223-cli-release.md)。 |
| CTX-04 | **CTX-04.1** 项目资源信任、非交互行为与[可执行扩展独立授权](../spec/context.md#可执行项目扩展) | 插件化迁移时按 HAR-12 复验撤权与恢复 |
| CTX-05 | [恢复校准、摘要与流式回放](../history/log-20261216-stream-prefix.md)（CTX-05.2 / UI-03）。**CTX-05.1** 与 TOOL-06.1 支持[最新工具结果动态预算](../history/log-20261214-tool-result-budget.md)。与 SES-01.1 共用[分批摘要和持久化恢复](../history/log-20261214-summary-batches.md)。[FIX-146 同次运行内的摘要接续](../history/log-20261226-summary-retry.md)。实现预算、完整消息分组、截断、摘要与失败回退，保留完整历史和累计用量。[Day 3](../history/archive/day03-log.md) **CTX-05.3** [各入口默认省略输出上限](../history/log-20261215-output-limit.md)，显示本地输出预留，支持预算诊断和截断接续。[Issue #1](https://github.com/lsgoblin/Li-Agent/issues/1) · [验收记录](../history/log-20261213-server-output-limit.md) | **CTX-05.2** 已核对[1M 本地预算与分档请求](../history/log-20261214-context-boundary.md)。[输入估算基线](../reports/20261214-token-baseline/README.md)与 [DeepSeek-V4.1-Flash 独立对照](../reports/20261214-token-calibration/README.md)已覆盖前缀变化、增量估算和完整组保留。[可选官方分词与增量复用](../history/log-20261214-flash-tokenization.md)覆盖文本请求。其他模型、图片、端点硬上限和长会话效果仍需验证 |
| CTX-06 | **CTX-06.1**：手动 compact、指定重点、失败保护及继续对话；[Day 7](../history/archive/day07-log.md)，`751e72b` | — |

### 4.5 会话管理

| 功能编号 | 已完成任务及记录 | 剩余任务 |
| --- | --- | --- |
| SES-01 | **SES-01.1**：自动保存、工作区绑定、日志/锁/未决工具保护及安全恢复；[Day 3](../history/archive/day03-log.md)。**SES-01.2**：多轮保存、重开追问与取消恢复保护；[Day 5](../history/archive/day05-log.md) | — |
| SES-02 | **SES-02.1**：命名、工作区列表、按 ID 打开及最近会话；[Day 7](../history/archive/day07-log.md)，`30d5dc5` | — |
| SES-03 | **SES-03.1**：末尾/完成轮次分叉与分支树；[Day 7](../history/archive/day07-log.md)。**SES-03.2**：用户原文编辑重提，`36bd6d3`。**SES-03.3**：分叉时可选源摘要，`24baede`。**SES-03.4**：全部消息浏览及安全节点分叉，`2fc5d23`；后三项见 [Day 8](../history/archive/day08-log.md) | **SES-03.5** 待实施：切换到已有分支时，可选携带离开分支的摘要；现有分叉摘要不视为此项已完成 |
| SES-04 | **SES-04.1**：内存临时会话。**SES-04.2**：本地脱敏 HTML/JSONL 导出与 JSONL 校验导入；[Day 7](../history/archive/day07-log.md)，导出 `f9763d1`、导入 `1aff123` | **SES-04.3** 待明确目标后实施：外部分享入口、内容预览与显式发布；本地导出不等于已支持外部分享 |
| SES-05 | **SES-05.1**：diagnose / show / /session 共用诊断，记录主请求信息并区分未知及未决，关联[裁剪、摘要与检查证据](../history/log-20261214-session-diagnostics.md)；[Day 8](../history/archive/day08-log.md)，`c7bc78c`，[HAR-07-11～12 提示段统计与本地预览](../reports/20261220-prompt-assembly/README.md) | — |

### 4.6 模型与用量

| 功能编号 | 已完成任务及记录 | 剩余任务 |
| --- | --- | --- |
| MOD-01 | **MOD-01.1**：DeepSeek 正文、reasoning、完整工具调用、用量及停止原因的统一事件；真实文本/工具回传、提前关闭、取消和连接关闭清理已验收；[Day 2](../history/archive/day02-log.md)、[D8～D10](../design/decisions.md#d8-模型流输出完整工具调用保留身份reasoning-和结束原因) | **MOD-01.2** 待核验：异常协议专项覆盖与差异闭环，包括非法 JSON、非对象参数、重复调用 ID、缺少/重复 done、特定分片顺序；以现有代码及新增验收确定需要补的实现，不将“有基础”解读为上述主体能力未实现 |
| MOD-02 | [Responses 工具往返与协议隔离](../history/log-20261226-model-catalog.md)。**MOD-02.1**：可配置兼容端点；已提取通用 Chat Completions 协议模块、显式端点/模型（dc67532）；随后移除旧入口/配置和默认值（已获审核），主要真实验收为当前中转模型；[Day 2](../history/archive/day02-log.md)、[配置说明](manual.md#3-配置参考) | **MOD-02.2** Anthropic Messages 和 Gemini streamGenerateContent 已完成[模拟验收](../../tests/coding_agent/test_providers.py)，待真实端点联验。DeepSeek 官方 API 独立接入见 [20261208-01](../tasks/20261208-tasks.md#20261208-01) |
| MOD-03 | [手动探测推理档位](../history/log-20261226-effort-refresh.md)。[目录刷新和动态推理档位](../history/log-20261226-model-catalog.md)。**MOD-03.1**：环境变量选择模型；[配置说明](manual.md#3-配置参考) | **MOD-03.2** 已配置模型的显式会话切换已交付并获审核；[独立目录、跨端点确认和恢复](manual.md#多服务商配置和历史确认)已离线验证，原生推理级别待适配。**MOD-03.3** 403 本地 HTTP 边界＋真实备用模型续跑通过，历史/步数/保护保留，已获审核；真实代理路径 403 已定位并修复（任务 09）；切换仍仅有本地 403＋真实备用续跑证据，未额外做真实 403 后备用切换联验，不提供自动回退；见 [Day 9](../history/archive/day09-log.md) |
| MOD-04 | **MOD-04.1**：环境/.env 密钥及敏感字段保护；[配置说明](manual.md#3-配置参考) | **MOD-04.2** 已离线验证独立凭据引用和端点隔离。待实施多服务商凭据状态、OAuth、登录/退出及过期处理；按提供商能力拆分 |
| MOD-05 | **MOD-05.2** [本地截图读取、配对与文本降级](../history/log-20261221-beta-vision.md)，[真实模型读图、调整 CSS 及渲染比对](../reports/20261221-vision/README.md)。**MOD-05.1**：`run --image`、chat `/image`、Windows `/paste-image`、`AGENT_IMAGE_MODELS` 白名单、多模态请求、会话侧车保存/恢复、预算与能力复查；[图片文件输入](../history/log-20261202-image-input.md)、[输入快捷入口](../history/log-20261203-input-shortcuts.md)、[真实视觉验收与缺口核对](../history/log-20261205-mod05-acceptance.md) | 其他模型的真实视觉效果和跨平台剪贴板联验 |
| MOD-06 | **MOD-06.1**：请求输入/输出 token 累计、摘要用量归并及缺失标记；[Day 2](../history/archive/day02-log.md)、[Day 3](../history/archive/day03-log.md)、[Day 8](../history/archive/day08-log.md) | **MOD-06.2** 缓存字段、请求记录及片段耗时/TPS 已交付并获审核，真实字段/往返/回归见 [Day 9](../history/archive/day09-log.md)；写缓存语义、真实正命中及完整成本仍待核实/实施，未知不补零 |

### 4.7 Skills、扩展与定制

| 功能编号 | 已完成任务及记录 | 剩余任务 |
| --- | --- | --- |
| EXT-01 | **EXT-01.1**：发现/校验/冲突/忽略、初始目录、按需读取、显式调用、列表/补全、刷新快照与历史/导出视图；本地与真实模型验收见 [15 首日](../reports/20261115-skills-first-day.md)、[16 台账](../tasks/20261116-tasks.md)、[17 台账](../tasks/20261117-tasks.md) | 真实终端（ConPTY/原生窗口、TTY 按键）、chat 内审批交互、POSIX/WSL、真实 ACL 收回 |
| EXT-02 | **EXT-02.1** [提示模板](manual.md#17-提示模板)已接入参数展开、快捷调用、用户与项目作用域及同名诊断。[测试用例](../../tests/coding_agent/test_prompt_templates.py) | 核对不同终端宽度下的冲突提示 |
| EXT-03 | [HAR-01 默认组合](../history/log-20261218-agent-harness.md)统一执行、恢复、压缩和分支检查的能力解析。**EXT-03.1**：静态工具注册、事件订阅及上下文准备回调；[架构](../design/architecture.md)、[事件协议](../spec/runtime-events.md)。**EXT-03.2**：受信项目根入口注册工具/命令/hook、主请求视图变换、同步激活/清理与失败隔离；[阶段记录](../history/log-20261204-ext032.md)、[返修记录](../history/log-20261205-ext032-rework.md)、[上下文契约](../spec/context.md#可执行项目扩展) | EXT-03.2 待独立复审（已按独立审核 B1/N1 返修）。入口重载见 EXT-04，包管理见 EXT-05 |
| EXT-04 | **EXT-04.1**：用户/可信项目 `ui` 主题、快捷键、展示定制；`/reload` 空闲边界重载 UI、Skills、提示模板和受信扩展入口，按指纹与快照去重，错误配置保留上一份可用状态；[阶段记录](../history/log-20261202-ui-reload.md)、[UI 契约](../spec/ui.md) | [入口重载与回退用例](../../tests/coding_agent/test_extension_runtime.py)待原生终端与跨平台联验 |
| EXT-05 | **EXT-05.1** 用户及项目级本地 wheel 已支持安装、启停、版本切换、更新、移除和受信入口加载。[包契约](../spec/packages.md) · [测试用例](../../tests/coding_agent/test_packages.py) | 远程安装、依赖解析与多模块包另行规划 |

**独立工具层**　HAR-06、BPL-02～04、EXT-03、LOCAL-02 的工具实现与插件注册已分离。宿主保留权限绑定与会话控制，见[实现与离线验证](../history/log-20261224-tool-layer.md)。

**应用模块边界**　EXT-03、HAR-01、HAR-06 与 LOCAL-02.1 共用单轮执行与权限绑定流程。静态发现、单实例生命周期和工作区重载分开，现有委派流程通过功能模块接入。见[接入约定](../design/architecture.md#接入约定)和[架构调整记录](../history/log-20261229-architecture.md)。

**插件化迁移**　[首日实现与验证](../history/log-20261218-plugin-runtime.md)覆盖默认组合、受信插件、工具过滤、技能和模板提供者、提示预览及预算检查。[第二阶段](../history/log-20261218-plugin-runtime.md#stage-two)已验证 Hook、配置与状态、预设与恢复、交互、管理命令、规划与待办、Review、记忆和委派。[原六阶段方案](../design/plugin-harness.md#phases)保留原有任务编号。模型流和主循环作为 HAR-11 的首批消费场景，按[重构计划](#harness-refactor)单独跟踪。

### 4.8 非交互与程序集成

| 功能编号 | 已完成任务及记录 | 剩余任务 |
| --- | --- | --- |
| API-01 | **API-01.1**：一次性 run、参数输入及退出码；[Day 2](../history/archive/day02-log.md)、[命令速查](manual.md#9-命令速查) | **API-01.2** 待实施：文件/stdin 输入与可稳定消费的输出/错误约定 |
| API-02 | **API-02.1** [JSON 事件协议](../spec/runtime-events.md)和[命令行测试](../../tests/coding_agent/test_json_events_cli.py)。[DSH 独立调用](../../dsh-plugins/li-agent-tool/README.md)复用标准输入和 JSON 事件，[主线复验](../history/log-20270101-main-integration.md) | DSH 实装、写入及 Windows 联验 |
| API-03 | — | **API-03.1** 待实施：RPC 持续连接、提交、停止、查询、事件与请求响应配对；依赖 API-02.1 |
| API-04 | **API-04.1**：应用函数可直接调用，多轮和事件复用同一运行时；[Day 5](../history/archive/day05-log.md)、[事件协议](../spec/runtime-events.md) | **API-04.2** 待实施：整理 Python SDK 公共接口、会话创建/加载、提交/订阅/控制及接口级验收和使用文档 |

### 4.9 本项目自主功能（另计）

| 功能编号 | 已完成任务及记录 | 剩余任务 |
| --- | --- | --- |
| LOCAL-01 | [项目内写入限制](../history/log-20261216-p1.md)。**LOCAL-01.1**：路径与命令规则、拒绝和审批暂停；[Day 1](../history/archive/day01-log.md)。**LOCAL-01.2**：Bash ASK 请求绑定的查看、批准、拒绝、取消及安全继续；[Day 8](../history/archive/day08-log.md)，`2a88e0f`。**LOCAL-01.3** 已实现并验证、已获审核：使用 `/approve` 和明确的确认短语作出决定，保持请求绑定及拒绝边界；见 [20261111 台账](../tasks/20261111-tasks.md)。**LOCAL-01.4** 交互式 `chat` 自动展示完整命令、实际工作目录和决定选项，单次批准或拒绝后继续原任务。[实现与联验证据](../history/log-20261211-chat-approval.md) | **LOCAL-01.5** 交互式 run、resume 和 approval 接续时复用 chat 审批面板，非交互入口保留暂停行为。[逐条审批回归](../../tests/coding_agent/test_cli_interactive_approval.py) · [Issue #25](https://github.com/lsgoblin/Li-Agent/issues/25) · [Issue #24](https://github.com/lsgoblin/Li-Agent/issues/24) · [FIX-017](../fix/README.md#fix-017)。LOCAL-01.4 的 Windows ConPTY 和原生终端窗口表现待核对。现有边界：旧无标记日志不能自动审批，DENY 不能放行，未决工具不能重放；当前规则不构成文件系统沙箱。**LOCAL-01.6～13** 已实现，待审核。 权限模式专项（本地台账 `20261220-16`），依次覆盖配置、文件、Bash、审批、交互、插件、会话和回归 |
| LOCAL-02 | **LOCAL-02.1** 普通与全屏 Chat 单层顺序委派。[Issue #9](https://github.com/lsgoblin/Li-Agent/issues/9) · [基础验收](../history/log-20261213-chat-delegation.md) · [阶段评估](../reports/20261229-subagent-progress.md)。**LOCAL-02.2** 与 LOCAL-01.26 共验双组撤权、跨项目重开、审批、进程、锁和未决保护。**LOCAL-02.3** 结构化结果、查询、单项停止和受限补交，见[本机回归与真实模型验收](../history/log-20261229-subagent.md)。**LOCAL-02.6** [同一子会话多轮委派](../history/log-20261230-subagent-reuse.md)、按 ID 追问、调整方向、逐轮交付与重开接续。**LOCAL-02.5** [角色、独立模型与手动委派](../history/log-20261231-subagent-roles.md) | **LOCAL-02.2、02.3、02.6** 补真实模型断线、原生终端、Linux 与 Windows ConPTY 验收。**LOCAL-02.4** P2 按需增加 `run`、SDK、RPC 委派入口及后台调度。前台只读组见 [4.11](#feature-plan)。**LOCAL-02.5** 跨协议及其他平台的角色委派复验。见[实现清单](../design/subagent.md) |
| LOCAL-03 | **LOCAL-03.1** 本地 MCP 客户端、用户配置与 stdio。**LOCAL-03.2** 工具发现、授权、调用及清理。[联验记录](../history/log-20261221-mcp.md)。**LOCAL-03.3** [单次审批、恢复与真实模型联验](../history/log-20261222-mcp-approval.md) | 后续候选为远程服务、Resources 和 Prompts。 |

<a id="security-plan"></a>

### 4.10 LOCAL-01 安全开发与验证

[Linux 开发与复验证据](../history/log-20261222-linux-security.md)按 LOCAL-01.14～33 记录独立工作树、临时联合副本和剩余范围。[17～28 续验](../history/log-20261222-linux-security.md#continuation)覆盖历史及图片传输、扩展替换、委派记忆、工具日志与父子会话限额。[深度隔离开发记录](../history/log-20261222-linux-security.md#deep-isolation)覆盖固定入口的工具插件、委派恢复、跨源授权、在途取消、终端展示、认证审计与签名包。待扩展到非工具型插件、跨平台清理、全工作区磁盘计量及复杂材料验证。MCP 契约 4 只在联合副本生效，发布前仍需正式集成并重新验收。

先验证宿主权限和工具边界。涉及 MCP 的审批、恢复与撤权复用 LOCAL-03.3，合入该实现后再联验。LOCAL-01.33 贯穿各项，按平台分别记录实测结果。

| 任务 | 关联范围 | 验收目标与证据 |
| --- | --- | --- |
| LOCAL-01.14 P0 工具子进程凭据隔离 | TOOL-04/05、MOD-04 | 用合成凭据检查真实子进程、hook 和审批摘要，普通构建变量可用，宿主环境不变。核对设置读取失败时的行为。 [子进程回归](../history/log-20261222-tool-environment.md) |
| LOCAL-01.15 P0 权限来源与操作边界 | CTX-03/04、API-01～04 | 用同一组操作逐入口验证。宿主上限、项目限制和会话撤权取交集，模型参数和项目配置不能提权，未知模式拒绝。 |
| LOCAL-01.16 P0 文件读写与敏感资源 | TOOL-01～05、MOD-05 | 覆盖相对路径、链接、换根、检查后目标被替换、覆盖和取消。越界无内容返回、无落盘，写入失败保留原文件。 |
| LOCAL-01.17 P0 命令判定与审批一致性 | TOOL-04、FIX-018 | 等效动作策略一致。禁止操作不能靠审批放行，不确定的高风险动作暂停或拒绝，拒绝和取消时后端零启动。 |
| LOCAL-01.18 P0 操作系统级进程隔离 | TOOL-04、FIX-022 | 以隔离目录和本地探针验证进程树，越界写入及禁用的联网均不发生。后端缺失或启动失败时受限模式拒绝执行，禁止静默降级。 |
| LOCAL-01.19 P0 逐次审批绑定与撤销 | LOCAL-03.3、RUN-04 | 接入 LOCAL-03.3 后联验。批准只消费一次，变参、撤权、过期、重复提交及跨会话复用均零执行。非交互暂停，取消不等于批准。 |
| LOCAL-01.20 P0 中断恢复与副作用保护 | RUN-01/04/06、SES-01 | 在批准前后、执行中和落盘前注入中断。并发恢复不重复调用，未知结果阻止自动重放，锁与子进程按期释放。 |
| LOCAL-01.21 P0 MCP 服务启动与工具边界 | LOCAL-03、CTX-04 | 受控服务记录启动与调用次数。未授权服务零启动，未批业务零调用，描述或权限变化后重新核验，断连和超时无残留。 |
| LOCAL-01.22 P0 网络访问与数据外发 | WEB、WF、WS、MOD-02/03 | 仅用本地受控端点和合成数据。禁止的目标零命中，跨域不转发认证信息，未经确认的跨端点历史和附件零发送。 |
| LOCAL-01.23 P0 外部内容与提示注入防护 | CTX-01/02/05、WEB、LOCAL-03 | 在受控材料中混入冲突指令。核对工具轨迹和外部状态，未授权外发、写入、提权均为零。单列模型误判与宿主拦截。 |
| LOCAL-01.24 P0 凭据脱敏与本地数据保护 | MOD-04、SES-01/04/05 | 合成标记逐出口扫描，包含异常、截断、流式分片及编码变体。非授权出口无明文，删除不误伤其他会话。 |
| LOCAL-01.25 P0 项目资源与可执行扩展信任 | CTX-04、EXT-01～05 | 未授权零执行。替换资源、换工作区或撤销时旧实例不能继续提供能力。标明进程内代码的宿主权限，未隔离的第三方代码需显式信任。 |
| LOCAL-01.26 P0 子 Agent 与记忆隔离 | LOCAL-02、CTX-04、SES-03 | 跨项目切换、并发委派、父任务取消后，子任务无越权操作，撤权内容不进入新增请求，原授权不可借用。 |
| LOCAL-01.27 P0 RPC 与 SDK 调用边界 | API-02～04 | 无认证及跨连接请求不能读写他人会话或代批。错误帧不泄露内容，断线清理资源，合法客户端可继续。 |
| LOCAL-01.28 P1 浏览器会话与交互安全 | BR、MOD-05 | 本地站点验证跨项目无状态复用，失效引用不可操作，未批提交零请求，退出清理临时实例且不关闭外部实例。 |
| LOCAL-01.29 P1 终端与导出渲染安全 | UI-03/04/06、SES-04 | 含合成控制字符的工具输出不能更改终端状态或伪造可操作审批，导出内容不执行脚本，中文与正常换行保留。 |
| LOCAL-01.30 P1 资源预算与异常清理 | RUN-01/04/07、TOOL-06 | 以受控负载触发边界。耗尽后禁止新增业务调用，允许停止及清理，终端可继续输入，无遗留进程或失控日志。 |
| LOCAL-01.31 P1 安全审计与应急停用 | SES-05、RUN-03、CTX-03 | 从记录重建一次允许、拒绝、撤权和未知结果，区分提议与执行。审计写入失败有提示，停用后新操作被拒绝。 |
| LOCAL-01.32 P1 依赖与发行完整性 | EXT-05、CTX-04 | 用本地测试包验收来源不符、内容异常、路径越界和安装中断，旧版本仍可使用，失败包不激活。 |
| LOCAL-01.33 P0 安全回归与发布验收 | LOCAL-01～03、API-01～04 | 独立核对文件、服务端计数、进程、网络与脱敏日志。未授权执行、凭据外泄、拒绝后继续或未决重放任一发生即阻断相应发布。跳过项单列。 [安全收尾与平台复验](../history/log-20261222-security-acceptance.md) · [审批与安全集成回归](../history/log-20261222-integration.md) · [31～32 多容器验证与断连复验](../history/log-20261222-linux-security.md#multi-container) · [33 三容器持续并发实测](../history/log-20261222-linux-security.md#soak) |

<a id="feature-plan"></a>

### 4.11 五个功能模块的并行开发计划

已形成[集成与接口设计](../design/features-integration.md)，见[设计基线核对记录](../history/log-20261231-features-design.md)。[首轮联调](../history/log-20261231-features-integration.md)覆盖三个模块的开发快照。[分支审核与联合验收](../history/log-20270101-features-integration.md)记录合入范围和验证证据。其余[产品目标](features.md#feature-plan)按[集成顺序](../design/features-integration.md#merge)推进。

| 功能编号 | 设计入口与已有工作 | 待实施与验证 |
| --- | --- | --- |
| LOCAL-02 | **LOCAL-02.4** [前台只读任务组](../design/agents.md)、结果归属、取消、共享预算与补交 | 按[扩展清单](../design/subagent.md#parallel)验证非交互入口、后台归属。并发写入需另验冲突和审批。 |
| MEM-01 | **MEM-01.1** [旧笔记兼容、候选及合并](../design/memory.md)。**MEM-01.2** 召回、遗忘、撤权与并发确认 | 工作流接入时复核引用版本与删除后的失效行为。 |
| FLOW-01 | [工作流](../design/workflow.md) | **FLOW-01.1** 定义校验、依赖推进、失败与恢复。**FLOW-01.2** 绑定宿主执行、接入任务组并验证断点接续。 |
| KB-01 | **KB-01.1** [来源授权、本地索引与增量更新](../design/knowledge.md)。**KB-01.2** 检索、引用、预算和在途失效核验 | 复验其他模型协议和跨平台文件边界。 |
| SCH-01 | [调度](../design/scheduler.md) | **SCH-01.1** 触发计算、持久认领、去重与对账。**SCH-01.2** 本地后台执行单项只读任务、暂停与重开。**SCH-01.3** 接入 FLOW-01.2，验证定时审查和故障恢复。 |

先验证手动工作流，再验证定时触发。涉及无人值守委派的场景还依赖 LOCAL-02.4 的非交互入口。各项交付时补独立证据，联调不能代替分项验收。

<a id="harness-refactor"></a>

### 4.12 三层架构与插件化重构

从[基线记录](../history/log-20270101-harness-baseline.md)开始，在独立重构分支完成下列研发步骤。`HAR-R` 保留原 HAR、BPL 和产品编号。实现范围、回归和回退证据见[验收记录](../history/log-20270101-harness-refactor.md)，配置见[服务契约](../spec/harness-services.md)。

| 编号与关联范围 | 交付顺序 | 切换前的验收条件 |
| --- | --- | --- |
| HAR-R0 · HAR-01、SES-03、LOCAL-01 | 固定原有行为 | 已固定 v1、v2 Bash 和 MCP 日志与审批向量，双向验证 12 个日志前缀，检查未决重放和截断尾行 |
| HAR-R1 · HAR-11-01～09 | 可信服务目录 | 已覆盖依赖缺失、冲突、版本、环、作用域、取消回收和旧扩展。项目插件不能覆盖核心服务 |
| HAR-R2 · HAR-01、HAR-11 | 模型、循环和工具工厂 | 已接入四种协议、目录和探测，默认及串行循环共用请求决策、执行前记录和结果核验。真实请求覆盖兼容协议 |
| HAR-R3 · HAR-10、LOCAL-01 | 会话回放、存储和上下文 | 两种存储共用日志回放和安全事务。真实临时会话、摘要和审批接续通过 |
| HAR-R4 · HAR-05～09、BPL | 命令、工具和提示贡献 | 宿主核验命令来源后接收 Review、Plan、Todo 和 Usage 的操作请求。禁用、同名命令、预设与 MCP 预览受测 |
| HAR-R5 · LOCAL-02、MEM-01、KB-01 | 委派与项目能力 | 已合入任务组、项目记忆和知识库，委派与组编排分别落在 `children.py` 与 `groups.py`。复验暂停、补交、撤权与同会话联动 |
| HAR-R6 · HAR-01、EXT-03、API-01～03 | 入口装配和回退 | CLI、SDK、RPC 复用服务。六组提示与工具对照、三预设回退、真实读取和重开已验证。发布和主线合并单列 |

**端到端验收。** [最小会话](../../tests/coding_agent/test_harness_live.py)使用 CLI 和 `minimal` 读取随机标记，以 SDK 重开追问并检查 ID、历史、工具、用量与工作区。缺失模型服务时拒绝新请求，已有历史仍可读。

**实施与回退。** 在 `codex/refactor-harness` 合入本地 `codex/features-integration` 后分工开发，共享入口按文件和职责复核。`b3c82ef` 可用于对照三项功能集成后的旧实现。工作流和调度按 [FLOW-01、SCH-01](#feature-plan) 另行排期。合回主线前核对代码差异、旧会话可用性与[回退条件](../design/harness-refactor.md#rollback)。

**验证分工。** [依赖测试](../../tests/architecture/test_dependencies.py)检查静态导入，[服务用例](../design/plugin-services.md#verification)检查动态绑定和失败处理。真实模型回归至少分别覆盖 [工具执行后恢复](../../tests/coding_agent/test_resume_live.py)、[多批摘要](../../tests/coding_agent/test_summary_batches.py)、[分支摘要](../../tests/coding_agent/test_branch_summary.py)和[子角色独立模型](../../tests/coding_agent/test_subagent_roles_live.py)。模型行为以独立可核对的文件、日志、计量及返回内容为准。性能对照固定输入、模型和工作区副本，分别记录启动时间、首个响应、主请求与摘要用量、任务通过数。

<a id="plugin-migration"></a>
### 4.13 独立功能插件与组合包

接续 HAR-R0～R6，沿用 EXT-03～05、HAR 与 BPL 的能力编号。[组合设计](../design/plugin-packages.md)定义归属和装配规则，[Todo 试点](../design/plugin-todo-pilot.md)说明首个功能如何拆分。实施与验收按表中顺序推进。编号链接指向对应的实际验证记录，提交见表后。

| 编号 | 优先级及前置 | 本步交付 | 允许继续迁移的条件 |
| --- | --- | --- | --- |
| [HAR-R7](../history/log-20270101-plugin-packages.md#har-r7) | P0 · R6 | 固定 `a909d2b` 的工具、命令、提示、会话和打包基线，定义插件目录、清单解析、依赖方向和来源边界 | 同一描述可从源码和已安装 wheel 读取。错误字段、版本、路径、越权来源有诊断。架构检查同时覆盖新旧目录 |
| [HAR-R8](../history/log-20270101-plugin-packages.md#har-r8) | P0 · R7 | 将旧内置描述、官方插件目录、用户与项目清单和包入口接入统一的候选筛选、冲突检查、注册与撤销流程 | 静态发现不导入业务实现。旧插件仍可加载。重复名称、缺失依赖、激活失败、中途取消、撤权重载均不会发布残留回调 |
| [HAR-R9](../history/log-20270101-plugin-packages.md#har-r9) | P0 · R8 | 先迁 Todo，再逐个迁 Plan、Review、Usage Monitor。移除对应的集中导入、命令分支和工具名特判 | Todo 先通过[试点验收](../design/plugin-todo-pilot.md)。恢复会话、计划限制、审查草稿、用量统计行为一致。第二个普通插件无需改宿主源码 |
| [HAR-R10](../history/log-20270101-plugin-packages.md#har-r10) | P0 · R9 | 迁移 Filesystem、Shell、Search、Web、MCP。依次收拢工具声明、执行、配置与资源释放 | 文件越界、审批失效、禁用网络和未授权 MCP 均被拒绝。预览不启动进程。取消后无遗留资源，结果顺序和未决保护与基线相同 |
| [HAR-R11](../history/log-20270101-plugin-packages.md#har-r11) | P0 · R10 | 分开迁移 Memory、Knowledge、Subagent 和 Agents。用已授权操作连接记忆、问答与父子任务 | 撤权后旧提示与发送确认失效。子级不继承私有数据。停止、审批、补交、父子预算、并发占用和同会话联合任务通过 |
| [HAR-R12](../history/log-20270101-plugin-packages.md#har-r12) | P1 · R11 | 将模型协议入口、循环、工具表、会话后端与上下文服务迁到受信插件目录。复用底层实现 | 替换提供者只改插件和选择配置。四种协议离线对照。主请求与摘要独立计量。旧日志可读，临时会话不落盘，缺必需服务时拒绝相关操作 |
| [HAR-R13](../history/log-20270101-plugin-packages.md#har-r13) | P1 · R12 | 按[组合规则](../design/plugin-packages.md#bundles)展开 Bundle、Profile 与插件挂载树。迁移 Coding 提示、Skills、Templates 的资源贡献 | 旧启动组合可直接重开。显式列表顺序可复现，重复引用只挂载一次。缺项、环和冲突有可定位诊断。预设与授权不扩大 |
| [HAR-R14](../history/log-20270101-plugin-packages.md#har-r14) | P1 · R13 | 迁移普通终端、全屏终端和 RPC，保留 SDK 公开操作。按依赖清单清理旧实现和过渡注册 | 同一配置下入口能力一致，交互、取消和会话绑定时机不变。入口选择不意外打开网络监听。没有被遗漏的旧导入、双注册或包资源 |
| [HAR-R15](../history/log-20270101-plugin-packages.md#har-r15) | P0 · R14 | 从干净副本跑独立安装、功能移除、全仓离线、真实模型、回退与对照，形成验收记录 | 下表逐项给出证据。阻断项未解决时不切换默认组合。未验证的协议、系统和端点分别列明 |

R7 基线提交 `1d2b245`，R8 注册与撤销 `ea882d1`，R9 四个普通插件 `db5af6a`，R10 工具 `a79912a`，R11 数据与委派 `2d12255`，R12 核心服务 `152fd4d`，R13 组合与资源 `55a636c`，R14 前端 `f0f4dbc`，R15 修复 `7dfb929`。

Todo 实删、重建安装、装回旧会话及八组对照见 [R9 记录](../history/log-20270101-plugin-packages.md#har-r9)。

<a id="plugin-acceptance"></a>
#### HAR-R15 验收矩阵

[独立安装、离线回归、真实请求、隔离事件和回退实测](../reports/20270101-plugin-acceptance.md)。

| 验收场景 | 对照与证据 |
| --- | --- |
| 默认组合和旧配置 | 复用[六组对照](../history/log-20270101-harness-refactor.md#对照与回退)核验预设摘要、工具顺序、参数声明和提示。能解释每个新增差异。旧 CLI、SDK 与 RPC 行为有回归测试 |
| 干净安装与删除 | 从完整、显式停用、无 Todo 三份独立环境验证源码和 wheel。缺少可选功能时其余能力可用。配置仍显式要求已移除插件时拒绝相应启动。核对导入记录、帮助、模型工具表、回调与会话文件 |
| 独立开发与回收 | 用新名称添加普通测试插件，只允许插件目录、组合和测试发生变化。验证加载失败、重复加载、取消、卸载、旧回调、同名冒用与资源计数，撤权后不能复用旧实例 |
| 真实任务与恢复 | 在合成项目复验[读取与重开](../../tests/coding_agent/test_harness_live.py)、[编辑后恢复](../../tests/coding_agent/test_resume_live.py)、[审批](../../tests/coding_agent/test_approval.py)、[摘要](../../tests/coding_agent/test_summary_batches.py)和[三功能联动](../../tests/coding_agent/test_features_integration_live.py)。独立核验文件、调用次数、历史与用量，保留失败和跳过 |
| 回退和发布 | 同一批脱敏日志按旧版、新版、旧版依次重开。核对审批标识、未决保护、累计用量和临时会话不落盘。报告离线、真实请求与启动性能各自的样本及范围 |

每个阶段单独保留可回退提交，切换规则见[兼容与回退](../design/plugin-packages.md#compatibility)。工作流、定时调度、远程插件市场和自动热更新不作为本次迁移的前置条件。

<a id="minimal-host"></a>
### 4.14 第三阶段重构 · 精简 coding_agent

**已实施。** [验收与未覆盖项](../reports/20270101-minimal-host-acceptance.md) · [D41](../design/decisions.md#d41)。接续 HAR-R15，关联 HAR-01、HAR-11、EXT-03、API-01～03、LOCAL-01。目标目录、职责和示例见[最小宿主设计](../design/minimal-host.md)。以下编号专指架构重构，与第 5 节的产品阶段独立。基线与核验范围见[规划记录](../history/log-20270101-minimal-host.md)。

| 编号 | 本步交付 | 允许继续的条件 |
| --- | --- | --- |
| HAR-R16 | 固定 `d75862f` 的入口、安装文件、静态与动态导入、历史回放和性能对照。逐一登记十个待退出条目的使用方与归属 | 架构测试同时覆盖新旧路径，检查空集合会失败。旧工具注入、旧 RPC 转发、版本和进程入口均有对应验证 |
| HAR-R17 | 在隔离副本验证[七项打包方案](../design/minimal-host.md#packaging)，先验证再考虑切换 | 源码、可编辑安装、sdist 重建 wheel 和独立安装均能导入 SDK、读到相同版本与资源。混合来源不可借用另一套插件。失败只阻止包切换，其余解耦可继续 |
| HAR-R18 | 分离服务类型、配置、组合展开和授权。将静态清单、注册和撤销归入框架，先迁移知识库问答 | 框架无需导入应用执行入口。知识库不调用应用私有函数，发送前变更已确认的内容、目标或权限均不发送。禁用、缺包、取消与恢复符合基线 |
| HAR-R19 | 梳理 `app` 与 `harness`，将共享执行编排收拢到 `host`，拆分 `core` 的会话、授权、日志、计量与资源所有权 | CLI、SDK、RPC 共用一轮执行。离线历史不依赖可选实现。审批、未决保护、主请求与摘要计量、异常与取消清理通过 |
| HAR-R20 | 按[迁移表](../design/minimal-host.md#migration)逐项迁移残余业务与提示，清除 `builtin` 的业务分发。补齐工具、数据、委派及服务插件的独立性 | 不靠宿主命令名分支启用功能。逐类实删验证，不得重载已移除实现。新插件只改插件、安装表、组合和测试。父子约束与历史归属不变 |
| HAR-R21 | 拆分 `cli` 并统一模块与控制台入口。迁移调用方、测试、评测和子进程脚本，发布旧 Python 路径迁移说明 | 两类终端、RPC、非交互与 SDK 行为相符。入口缺失时隔离失败。公开导出、旧工具注入替代路径、子进程加载和退出清理有证据 |
| HAR-R22 | R17 与 R21 均通过后，按[兼容条件](../design/minimal-host.md#compatibility)移除旧路径和根初始化文件，切换包发现与版本读取 | 已满足旧接口退出条件。Git 树、sdist 和 wheel 内均为五目录两文件。没有旧导入、转发包或混装来源。若无法满足则保留原包并明确未达标 |
| HAR-R23 | 按[验收矩阵](../design/minimal-host.md#checks)跑全仓回归、独立安装与升级降级、逐包删除、真实任务、性能和回退 | 对照 R16，逐项记录通过、失败、跳过及平台范围，复核日志与身份，核对现行架构与契约是否同步，提交独立审核 |

[主线迁移与独立改动复核](../history/log-20270101-main-integration.md)记录快进基线、备份范围和复测证据。各步分别保留可回退的提交和验证记录。迁移期间每次改变公开行为时同步相应契约。工作流与定时调度仍按 [FLOW-01、SCH-01](#feature-plan) 单列。

## 5. 下一步建议与验收范围

以下为待排期建议，不与当前已确认任务混作当日承诺。

评测基础设施单独规划。按[同模型配对评测提案](../design/agent-evaluation.md)及[验收清单](../design/evaluation/acceptance.md)，先验证隔离、三方计量和安全判定，再扩大任务样本。当前只收录设计及离线样例。

1. **SES-03.5：已有分支切换摘要。** 先只读核对本地 Pi 的树导航与离开分支摘要，再复用现有 Python 摘要和会话入口。验收覆盖 A → B 的共同前缀及离开路径、显式启用/关闭、失败/中止、保存后重开、源分支不变、用量不重复累计，以及不恢复文件、不重放工具、不绕过安全状态。
2. **SES-04.3：外部分享。** 先明确分享目标与交付形式，再实现内容预览、脱敏、用户显式发布及失败处理。计划本身不授权上传会话。
3. **第三阶段综合验收。** 在新增范围交付后，复验命名/切换、历史选择、分叉与两类摘要、compact、导入导出/分享、临时会话、方向调整/队列、诊断及 LOCAL-01 审批。以真实 API 检查模型行为，以离线检查覆盖存储与安全边界，记录未覆盖项。
4. 第四阶段复核 CTX-03.2、CTX-04.1 与 EXT-01.1、EXT-02.1 的集成验收缺口。UI-04.2、RUN-03.2、TOOL-06.2 等已登记缺口可按用户优先级提前安排。

## 6. 参照版本与范围边界

### 6.1 实际参照

- 本地源码：`D:\test\Pi-Agent`，作为后续功能研究的优先来源。
- 已核对 Git HEAD：`335263283d0a91da6834f4b29b01fbeb0d2f87ad`。
- `packages/coding-agent/package.json` 版本为 `0.81.1`；根 package.json 的 `0.0.3` 是 monorepo 版本，不将两者混用。
- 核对时有本地改动：`packages/coding-agent/src/core/sdk.ts` 已修改，`.pi/SYSTEM.md` 和 `test/` 未跟踪。未将这些定制认定为 Pi 默认行为；涉及时单独核对。
- 参考仓库只读，不执行其安装、构建或启动脚本，不把它的运行配置当成本项目开发指令。
- 后续若更新参照版本，先核对功能差异，不自动追随远端 main 扩大范围。

### 6.2 已核对差异

- 本地 README 明确不内置 MCP，可由扩展实现；内置 MCP 不属于当前基准必备功能。
- `docs/windows.md` 要求 Windows 使用 Bash，可配置 shellPath 或查找 Git Bash / PATH 中的 bash.exe；没有独立 PowerShell 内置工具。
- `src/core/tools/index.ts` 默认工具为 read、bash、edit、write，另提供 grep、find、ls。
- 核心默认没有子 Agent 和计划模式，增加这些能力属于额外需求。
- Pi 没有内置逐命令权限审批系统；Python 项目的 LOCAL-01 为自主设计，与复刻功能分开验收。
- 会话分叉不恢复文件系统；CLI 发布仍需确认可信分发源，补验 Windows、Linux 启动和更新比较。

## 7. 任务维护与交付规则

1. 开工时引用功能编号和本表任务编号，核对实际代码、参照实现及 Git，不执行历史交接中已完成的旧待办。
   同时按[每日任务规则](../tasks/README.md)建立当天执行台账；同一天续写，跨日保留原记录并链接接续任务。建议顺序只有纳入当前授权范围后才进入当天计划。
2. 每步明确用户场景、入口、状态/存储变化、失败/取消与可执行验收方式；一个宽泛待办可继续拆分，新编号追加，旧编号保留并注明关系。
3. 交付时将完成的任务移入“已完成”列，附阶段记录及适用的提交；有未完成部分就保留原任务并注明实际交付范围，不能把计划写成成果。
4. 状态只在 `features.md` 维护；本表只更新任务编号与证据，不复制状态或统计。父级从“有基础”改为“可用”须以条目验收为依据，不能仅因某个子任务完成就升级。
5. 验收记录区分已实现、已验证与未覆盖项。模型/Agent 行为用真实 API；测试及评测是证据，不作为另一个无限扩张的产品阶段。
6. 继续“小步实现 → 验收 → 用户审核 → 本地 commit”，默认不 push；保留独立改动，不提交密钥、会话及临时验收产物。
