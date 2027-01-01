# 文档导航

**Li-Agent** 是用 Python 实现的终端编程 Agent，命令入口为 `li-agent`。产品参照版本与差异记录在[路线图](product/roadmap.md#6-参照版本与范围边界)。

**重构阅读顺序**　[当前架构](design/architecture.md#入口与数据流) → [三层架构与插件组合](design/harness-refactor.md) → [服务接口](spec/harness-services.md) → [迁移与验收](product/roadmap.md#harness-refactor)。

**独立功能插件**　[独立功能插件与组合](design/plugin-packages.md) → [Todo 试点](design/plugin-todo-pilot.md) → [HAR-R7～R15](product/roadmap.md#plugin-migration)。随包清单与组合示例见[服务接口](spec/harness-services.md)。

**第三阶段重构**　[最小宿主与七项顶层](design/minimal-host.md) → [HAR-R16～R23](product/roadmap.md#minimal-host) · [实施记录](history/log-20270101-minimal-host.md) · [验收与限制](reports/20270101-minimal-host-acceptance.md)。

各版本的安装包、主要变化和使用限制见[更新日志](../CHANGELOG.md)。

## 1. 文档规则

文档按规则分类：

| 类别 | 目录/文件 | 规则 |
| --- | --- | --- |
| **活文档** | `product/features.md`、`product/manual.md`、`spec/`、`design/architecture.md` | 只描述当前事实；禁止日期段落，禁止“本轮/今日/待审核/暂保持”等时效词 |
| **缺陷台账** | `fix/README.md` | 只记缺陷事实、位置、证据与状态；状态原地更新，不写解决方案，不删除条目 |
| **追加记录** | `design/decisions.md` | 只追加，不改写旧条；可带决策日期作为标识 |
| **设计文档** | `design/harness-refactor.md`、`design/plugin-services.md`、各专项设计 | 说明目标、取舍、验收与基线。未发布接口只作为示意，实施后再更新现行契约 |
| **快照** | `tasks/`、`history/`、`reports/` | 允许日期；写完即冻结，不回改；纠正结论写在新快照里 |

每个事实只有一个家：

| 事实 | 唯一位置 |
| --- | --- |
| 功能编号、状态、优先级、验收标准、已知限制 | [product/features.md](product/features.md) |
| 任务编号与完成证据 | [product/roadmap.md](product/roadmap.md) |
| 实现契约（参数、协议、阈值、格式） | [spec/](spec/) |
| 模块结构与设计取舍 | [design/](design/) |
| 用户操作方式 | [product/manual.md](product/manual.md) |
| 缺陷与待优化项的事实、位置、证据和状态 | [fix/README.md](fix/README.md) |
| 按日过程、审核与提交登记 | [tasks/](tasks/) |
| 阶段历史与交接快照 | [history/](history/) |
| 一次性验收与评测报告 | [reports/](reports/) |

写入规则：

1. 新事实先找“家”，没有家才新建文件，并在本页登记。
2. 功能状态只在 `features.md` 维护。路线图只追加任务编号与证据。
3. 实现契约变更只改 `spec/`，其他文档用链接指向，不复制细节。
4. 按日过程只写进 `tasks/YYYYMMDD-tasks.md`；`history/` 与 `reports/` 写完不改。

<a id="design-maintenance"></a>

### 如何核对设计文档

以 [项目架构](design/architecture.md) 为现状入口，设计提案标明基线和未实施范围。维护时用 `git diff <基线> -- src/ pyproject.toml` 和 `git status --short` 核对变更，再沿调用路径检查实现和测试。[决策](design/decisions.md)按编号追加，注明保留或取代的内容。

<a id="design-archive"></a>

旧版整份草稿可在本地 `design/archive/` 保存。历史快照里的路径按当时提交查阅，例如 `git show cd5f6c5:docs/design/plugin-harness.md`。已收录且仍有链接的设计文件保留在 Git，避免其他工作树依赖本地副本。

### 哪些文件随仓库发布

- 本地设计归档、新增的每日台账、交接快照和 `docs/Notes/` 下的个人笔记默认留在本地。已收录的历史记录仍可从 Git 查阅。本地材料在导航中用路径标注。
- 默认会话目录 `.agent-sessions/` 和已安装的项目包 `.coding-agent/packages/` 已忽略。自定义 `AGENT_SESSION_DIR` 或导出会话时，建议放在仓库外或根目录的 `output/` 下。修改会话路径不会自动更新 Git 规则。
- 评测副本放在 `evals/results/`，未整理的报告放在 `docs/reports/local/`。公开报告的原始数据可放在 `docs/reports/<主题>/raw/`。已有本地实验的路径见[忽略规则](../.gitignore)。
- 公开报告与必要的图片、脚本、脱敏统计放在 `docs/reports/<主题>/`。提交前用 `git add --dry-run --all` 预览候选文件，核对引用的附件是否齐全。对单个路径用 `git check-ignore -v --no-index 路径` 查看匹配规则。

## 2. 从哪里开始

| 目的 | 阅读入口 |
| --- | --- |
| 安装并使用产品 | [产品说明书](product/manual.md) |
| 每天开工、查任务与状态 | [每日任务规则与索引](tasks/README.md) |
| 开发子 Agent | [实现功能清单](design/subagent.md) · [产品验收目标](product/features.md#subagent) · 本地交接 `history/handoff-20261229-subagent-dev.md` |
| 任务组、项目记忆与知识库 | [集成方案](design/features-integration.md) · [只读组](design/agents.md) · [记忆](design/memory.md) · [知识库](design/knowledge.md) |
| 确定要做哪些功能、当前缺口和验收标准 | [产品功能清单](product/features.md) |
| 查剩余任务、交付顺序和验收记录 | [项目路线图](product/roadmap.md) |
| 查实现契约（事件、工具、审批、Skills、上下文、重试） | [事件协议](spec/runtime-events.md)、[工具契约](spec/tools.md)、[审批契约](spec/approval.md)、[Skills 契约](spec/skills.md)、[上下文契约](spec/context.md)、[重试策略](spec/retry.md)、[UI 定制契约](spec/ui.md)、[扩展包契约](spec/packages.md) |
| 在脚本中读取运行事件 | [JSONL 输出](spec/runtime-events.md#jsonl-输出)、[验收记录](history/log-20261201-json-events.md) |
| 从 Python 创建、恢复和控制会话 | [Python SDK](spec/sdk.md) |
| 自定义常用提示模板 | [提示模板契约](spec/prompt-templates.md)、[验收记录](history/log-20261201-prompt-templates.md) |
| 安装或移除静态资源扩展包 | [扩展包契约](spec/packages.md)、[验收记录](history/log-20261202-extension-packages.md) |
| 理解现有代码如何组织 | [项目架构](design/architecture.md) |
| 查插件服务如何选择与替换 | [使用示例](product/manual.md#harness-profile) · [服务接口](spec/harness-services.md) · [依赖解析](design/plugin-services.md#selection) · [生命周期](design/plugin-services.md#scopes) · [验收用例](design/plugin-services.md#verification) |
| 查重构起点与其他工作树的关系 | [基线与分支差异](history/log-20270101-harness-baseline.md#branches) · [五模块集成设计](design/features-integration.md) |
| 追溯原 HAR、BPL 编号 | [原插件化方案与实施清单](design/plugin-harness.md) |
| 对照 DeepSeek Harness 提示词与 Li-Agent 工具指导 | [DSH 组成、中文释义与七组对照](reports/20261220-dsh-prompts/README.md) |
| 查提示词分层、插件文案与评测方案 | [提示词组装专项设计](design/prompt-assembly.md) |
| 查设计选择及理由 | [决策记录](design/decisions.md) |
| 从 DSH 调用 Li-Agent | [宿主配置与授权范围](../dsh-plugins/li-agent-tool/README.md) |
| 查评测方案与样例 | [现有计划](design/evaluation-plan.md) · [同模型配对提案](design/agent-evaluation.md) · [离线判分与场景](design/evaluation/acceptance.md) |
| 查早期模块边界和委派范围 | [边界方案](design/module-boundaries.md) · [子 Agent 基础能力评估](reports/20261229-subagent-progress.md) |
| 查历史公开任务成绩和产品问题（已归档） | [Day 4 公开评测](reports/day4-public-eval.md)、[Day 6 公开复验](reports/day6-public-eval.md) |
| 查看 Bash 对齐证据 | [01-A～01-J 映射](reports/20261113-bash-alignment.md) |
| 查看 Skills 首日证据 | [首日交付报告](reports/20261115-skills-first-day.md) |
| 查看 Skills 边界回归、真实联验与 12 点映射 | [边界回归](reports/20261122-skills-boundary.md)、[真实联验](reports/20261122-skills-live.md)、[12 点映射](reports/20261122-skills-mapping.md) |
| 工厂新 v3 与 v2 同供应商复测 | DeepSeek 请求、供煤闭环与 Chrome 验收（本地 `reports/20261217-factory-v3/README.md`） |
| 工厂旧 v3 归档（同济网关，跨供应商对照） | 真实请求、持续模拟与 Chrome 验收（本地 `reports/20261217-factory-v3-tongji/README.md`） |
| 对比 Pi、Li 和 DSH 工厂游戏 | 三方结果与重复调用回放（本地 `reports/20261215-factory-pi/README.md`） |
| 对比 Li 与 DSH 工厂游戏 | 会话用量、审批及成品复测（本地 `reports/20261215-factory/README.md`） |
| 比较 Pi、Li 与官方 Tokenizer | 离线计量、裁剪与性能（本地 `reports/20261214-tokenizer/README.md`） |
| 查看上下文耗尽与自动摘要证据 | [上下文耗尽压力测试](reports/20261123-context-exhaustion.md) |
| 查看 UI/RUN/TOOL/MOD 四项核验结果 | [四项核验记录](reports/20261125-acceptance-ui-run-tool-model.md) |
| 查已知缺陷与待优化项 | [缺陷记录](fix/README.md) |
| 回顾某一天做了什么 | [阶段历史](#3-阶段历史) |
| 查看开发规则 | [项目 README](../README.md)、[全局规则](../.AGENTS.md) |

## 3. 阶段历史

| 文档 | 内容 |
| --- | --- |
| [Harness 主线迁移](history/log-20270101-main-integration.md) | [旧评测分支](history/log-20261222-agent-evaluation.md) · [模块边界基线](history/log-20261230-module-boundaries.md) |
| [第三阶段最小宿主规划与实施](history/log-20270101-minimal-host.md) | [七项发布与回退验收](reports/20270101-minimal-host-acceptance.md) · [D41](design/decisions.md#d41) |
| [独立插件设计与实施](history/log-20270101-plugin-packages.md) | [安装与真实验收](reports/20270101-plugin-acceptance.md) · 原设计交接 `history/handoff-20270101-plugin-packages.md` · 当前本地接续 `history/handoff-20270101-plugin-packages-2.md` |
| [三层架构与插件化重构验收](history/log-20270101-harness-refactor.md) | 服务装配、旧会话双向兼容、真实请求及平台边界，原本地接续 `history/handoff-20270101-harness-refactor.md` |
| [三层架构与插件化重构基线](history/log-20270101-harness-baseline.md) | 分支范围、隔离环境、回归结果与复现步骤 |
| [应用模块边界与单轮执行](history/log-20261229-architecture.md) | 插件生命周期、会话权限绑定、单层委派与架构回归验证 |
| [手动刷新推理档位](history/log-20261226-effort-refresh.md) | FIX-153 参数校验、缓存和请求边界 |
| [模型目录、协议与交付核对](history/log-20261226-model-catalog.md) | FIX-150～153 写入后自验、模型刷新、Responses 与推理档位 |
| [长任务与工具回归](history/log-20261226-runtime-checks.md) | FIX-145～150 内存对照、超时清理、变参失败与交付核对 |
| [自动摘要失败后的接续](history/log-20261226-summary-retry.md) | FIX-146 事件核对、连续运行与恢复回归 |
| [独立工具层与内置插件](history/log-20261224-tool-layer.md) | 依赖方向、权限基线与安装包验证 |
| [CLI 发布入口验收](history/log-20261223-cli-release.md) | 版本、终端入口、配置、补全与 wheel 离线验证 |
| [安全收尾与平台复验](history/log-20261222-security-acceptance.md) | [跨平台入口](../scripts/check_platform_security.py) · [文件与输出边界](../tests/coding_agent/test_release_boundaries.py) |
| [审批与安全集成回归](history/log-20261222-integration.md) | [MCP 契约](spec/mcp.md) · [跨进程验收](../tests/coding_agent/test_mcp.py) |
| [MCP 审批与合并后复验](history/log-20261222-mcp-approval.md) | [审批契约](spec/approval.md) · [缺陷复核](fix/README.md) |
| [Linux 安全边界验证](history/log-20261222-linux-security.md) | [安全计划](product/roadmap.md#security-plan) · [专项用例](../tests/coding_agent/test_security_boundaries.py) · [17～28 续验](history/log-20261222-linux-security.md#continuation) · [深度隔离](history/log-20261222-linux-security.md#deep-isolation) · [多容器复验](history/log-20261222-linux-security.md#multi-container) · [持续并发](history/log-20261222-linux-security.md#soak) |
| [工具子进程凭据隔离](history/log-20261222-tool-environment.md) | [安全计划](product/roadmap.md#security-plan) · [环境契约](spec/tools.md#tool-environment) |
| [本地 MCP 接入](history/log-20261221-mcp.md) · 当前接续（本地 `history/handoff-20261221-web-mcp.md`） | [使用说明](product/manual.md#mcp-plugin) · [工具契约](spec/mcp.md) · [离线测试](../tests/coding_agent/test_mcp.py) |
| [网页插件与浏览器联验](history/log-20261221-web-plugins.md) | [使用说明](product/manual.md#web-plugins) · [工具契约](spec/web.md) · [测试](../tests/coding_agent/web/) |
| [默认模型视觉验收](reports/20261221-vision/README.md) | 双图、会话追问、看图改 CSS、浏览器截图和聊天附图 |
| [Beta 截图和工具选择](history/log-20261221-beta-vision.md) | 离线请求、权限和会话回归 |
| [提示词组装](history/log-20261220-prompt-assembly.md) | [真实对照与逐请求计数](reports/20261220-prompt-assembly/README.md) · 第一版交接（本地 `history/handoff-20261220-prompt-assembly.md`） · 提示词审核接续（本地 `history/handoff-20261220-dsh-prompts.md`） |
| [Day 1](history/archive/day01-log.md) | 工程分层与本地工具 |
| [Day 2](history/archive/day02-log.md) | 模型流适配与最小 Agent 闭环 |
| [Day 3](history/archive/day03-log.md) | 上下文预算、摘要与会话恢复 |
| [Day 4](history/archive/day04-log.md) | 评测闭环、公开子集与阶段收尾 |
| [Day 5](history/archive/day05-log.md) | 交互终端、会话和中止验收 |
| [Day 6](history/archive/day06-log.md) | write、Bash、项目上下文与搜索工具 |
| [Day 7](history/archive/day07-log.md) | 会话管理、临时会话与运行控制 |
| [Day 8](history/archive/day08-log.md) | 消息编辑、分叉摘要、节点导航、诊断与自主审批 |
| [Day 9](history/archive/day09-log.md) | 模型切换、指标、通用接口、代理排障及提前排期 |
| [Day 10](history/archive/day10-log.md) | 输出/缩略、菜单、两模型复验、审批简写与综合验收 |
| [上下文溢出恢复](history/log-20261127-context-recovery.md) | live 夹具排查、诊断和安全恢复验证 |
| [会话落盘](history/log-20261127-session-persistence.md) | SES-01 日志体积、保存开销与恢复边界验收 |
| [chat 文本引用](history/log-20261128-chat-file-references.md) | UI-06.1 工作区文本引用、路径补全与会话快照 |
| [项目资源信任](history/log-20261201-project-resource-trust.md) | CTX-04.1 项目设置和 Skills 的授权、拒绝与续接验证 |
| [图片文件输入](history/log-20261202-image-input.md) | MOD-05.1 `run --image`、能力白名单、图片预算返修与能力复查 |
| [资源重载与终端定制](history/log-20261202-ui-reload.md) | EXT-04.1 主题/快捷键/展示、`/reload` 空闲边界与去重 |
| [扩展包管理](history/log-20261202-extension-packages.md) | EXT-05.1 本地 wheel 静态资源包、作用域、固定/更新/移除与失败隔离 |
| [用户与项目配置覆盖](history/log-20261203-config-overrides.md) | CTX-03 扩展运行参数、用户模型/Bash 默认、来源诊断与审批轻量读取 |
| [可执行项目扩展授权](history/log-20261204-project-extensions.md) | CTX-04.2 最小扩展入口、独立信任决定、越界/异常隔离与各入口回归 |
| [上下文窗口与长会话验收](history/log-20261204-context-window.md) | CTX-05 真实端点用量、长会话摘要、压缩后续视图与恢复验收 |
| [扩展生命周期、hook、命令与请求视图变换](history/log-20261204-ext032.md) | EXT-03.2 受信入口、激活/清理、事件 hook、chat 命令、视图变换与失败隔离 |
| [EXT-03.2 返修：内建命令保留集与事件副本隔离](history/log-20261205-ext032-rework.md) | 独立审核 REWORK 后的 B1/N1 返修与回归 |
| [图片输入真实视觉验收与缺口核对](history/log-20261205-mod05-acceptance.md) | MOD-05 本地入口/保存/恢复/能力门禁回环验收；真实视觉因无授权白名单受阻 |
| [会话保留期与归档](history/log-20261205-session-archive.md) | FIX-009 的归档、恢复、清理与离线验证 |
| [FIX-007 审批视口与长参数](history/log-20261205-fix007-approval-viewport.md) | 80×24 审批详情紧凑显示、溢出提示与翻页找回；Ctrl+O 长参数展开复验 |
| [FIX-005 `diagnose` 恢复指引复验](history/log-20261205-fix005-verify.md) | 短结果、自定义/特殊字符目录、真实 PowerShell 生成命令开同一会话；源码无需改，缺陷销项 |
| [工具批次并发调度](history/log-20261205-parallel-tools.md) | RUN-07 只读工具调度、顺序边界与持久化验收 |
| [回环 TCP RPC](history/log-20261205-rpc-loopback.md) | API-03 本机监听、鉴权、连接隔离和 stdio 回归 |
| [Python SDK](history/log-20261206-python-sdk.md) | API-04 进程内会话、订阅和取消验收 |
| [EXT-04 项目扩展代码重载](history/log-20261205-ext04-reload.md) | 空闲替换、失败保留、授权和工作区边界的本地验证 |
| [EXT-05 本地可执行扩展包](history/log-20261206-ext05-packages.md) | 安装、启用、更新、卸载与回滚的本机合成包验证 |
| [已配置模型目录与推理级别](history/log-20261205-model-catalog.md) | MOD-03 模型选择、图片能力配置、推理参数与 403 后恢复验收 |
| [本地凭据状态与脱敏](history/log-20261206-local-credentials.md) | MOD-04 有效来源、端点作用域、本地状态和认证错误脱敏 |
| [固定事件状态与结束原因脱敏返修](history/log-20261206-credential-redaction-rework.md) | MOD-04 B1/B2 独立审核返修与回归 |
| [本地用量与成本估算](history/log-20261206-usage-cost-estimate.md) | MOD-06 逐请求用量、可估算覆盖与按币种小计 |
| [终端欢迎页](history/log-20261211-chat-welcome.md) | UI-01.2 字标缩放、首条消息和后续对话验收 |
| [启动工作区与模型选择](history/log-20261211-chat-startup.md) | UI-01.3 启动配置、会话绑定与对话字标验收 |
| [交互式 Bash 审批](history/log-20261211-chat-approval.md) | LOCAL-01.4 自动展示、单次决定与请求绑定验收 |
| [可折叠编辑 Diff](history/log-20261211-edit-diff.md) | UI-04.4 单次编辑差异、焦点和滚动验收 |
| [聊天完成后的终端正文](history/log-20261212-chat-output.md) | UI-03.2 长正文的终端滚动、顺序及重复输出验收 |
| [全屏聊天侧栏](history/log-20261212-chat-sidebar.md) | UI-03.3 / UI-04.5 分栏操作、工具时间线与真实请求用量验收 |
| [Markdown 行内代码底色](history/log-20261212-inline-code-background.md) | FIX-013 行内代码背景与终端输出验证 |
| [工具卡片双击与交互历史](history/log-20261212-tool-card-history.md) | UI-04.6 普通和全屏聊天的卡片双击、输出和历史浏览验收 |
| [长任务不限步数](history/log-20261212-unlimited-steps.md) | RUN-01.2 步数上限、原轮接续和停止保护的本地验收 |
| [默认不限步数](history/log-20261212-default-unlimited-steps.md) | RUN-01.2 默认行为调整、旧设置兼容和接续验收 |
| [聊天输出预算与截断接续](history/log-20261212-output-profiles.md) | CTX-05.3 两档请求、终端显示、真实端点与工具恢复验证 |
| [聊天自动输出上限](history/log-20261213-auto-output-budget.md) | CTX-05.3 自动选择、命令行数值上限和本机配置复验 |
| [聊天统一输出上限](history/log-20261213-fixed-output-budget.md) | CTX-05.3 固定上限、手动调低和截断接续复验 |
| [移除聊天与接续的本地输出上限](history/log-20261213-server-output-limit.md) | CTX-05.3 请求体、输出预留与截断接续验收 |
| [默认 Agent 构建与轮次能力](history/log-20261218-agent-harness.md) | HAR-01 · EXT-03 / CTX-03 |
| [统一默认输出上限策略](history/log-20261215-output-limit.md) | CTX-05.3 · FIX-016 |
| [收敛提示与浏览器验收](history/log-20261214-convergence-browser.md) | RUN-01.1 / RUN-01.2 · #18、#20 |
| [分批摘要和持久化恢复](history/log-20261214-summary-batches.md) | CTX-05.1 / SES-01.1 · #13、#14 · FIX-014 |
| [最新工具结果动态预算](history/log-20261214-tool-result-budget.md) | CTX-05.1 / TOOL-06.1 · #12 · FIX-015 |
| [断流、工具回传、持续运行和写入范围](history/log-20261216-p1.md) | RUN-06 · TOOL-06 · RUN-01 · LOCAL-01 |
| [长流、恢复校准和摘要对照](history/log-20261216-stream-prefix.md) | UI-03 · CTX-05 · MOD-06.2 |
| [官方文本分词与片段缓存](history/log-20261214-flash-tokenization.md) | CTX-05.2 · DeepSeek-V4.1-Flash |
| [按模型校准输入估算](history/log-20261214-token-calibration.md) | CTX-05.2 [独立样本与历史保留对照](reports/20261214-token-calibration/README.md) |
| [输入 Token 估算基线](history/log-20261214-token-baseline.md) | CTX-05.2 [固定样本与历史回放](reports/20261214-token-baseline/README.md) |
| [1M 输入预算与端点实测](history/log-20261214-context-boundary.md) | CTX-05.2 本地边界、首尾取回及超时记录 |
| [会话诊断与检查证据](history/log-20261214-session-diagnostics.md) | SES-05.1 请求回放、自动摘要阶段和审批结果验收 |
| [Chat 子 Agent 委派](history/log-20261213-chat-delegation.md) | LOCAL-02.1 独立会话、真实模型结果回传、审批及停止验收 |
| [子会话复用与持续对话](history/log-20261230-subagent-reuse.md) | LOCAL-02.6 的逐轮交付、定向消息与真实模型验收 |
| [子 Agent 角色与模型配置](history/log-20261231-subagent-roles.md) | LOCAL-02.5 自动选角、独立模型、额度、接续和验证范围 |
| [三个功能分支的审核与验收](history/log-20270101-features-integration.md) | [方案基线](history/log-20261231-features-design.md) · [初次联调](history/log-20261231-features-integration.md) · LOCAL-02.4、MEM-01、KB-01 |
| [子会话隔离与任务管理](history/log-20261229-subagent.md) | LOCAL-02.2、LOCAL-01.26 与 LOCAL-02.3 的隔离回归、真实模型和终端验收 |

历史文件中的“当前”“待实现”、提交授权、测试数量及旧路径都对应记录发生时。它们用于追溯，不能覆盖用户后续要求、当前全局规则与产品计划。

历史快照中的部分路径指向当时的本地台账、交接或实验数据，克隆仓库后可能无法打开。

## 4. 目录

```text
docs/
├── README.md
├── product/              # 活文档：产品定义
│   ├── features.md         功能、状态、优先级、验收标准、已知限制
│   └── manual.md           用户操作说明
├── spec/                 # 活文档：实现契约
│   ├── harness-services.md 启动组合与服务接口
│   ├── runtime-events.md   运行事件协议
│   ├── tools.md            工具参数、输出、日志与进程
│   ├── approval.md         审批绑定与决定
│   ├── skills.md           Skills 格式、发现、信任与读取
│   ├── context.md          提示、预算、摘要与压缩
│   ├── ui.md               主题、快捷键、展示与重载
│   ├── packages.md         扩展包格式、作用域、安装与资源接入
│   └── retry.md            模型请求重试
├── design/               # 活文档：结构与取舍
│   ├── architecture.md     当前模块、依赖、入口
│   ├── harness-refactor.md 三层架构与插件组合
│   ├── plugin-services.md  服务声明、依赖与作用域
│   ├── plugin-packages.md  独立功能插件与组合设计
│   ├── plugin-todo-pilot.md Todo 首个迁移试点
│   ├── minimal-host.md     第三阶段最小宿主与目录迁移
│   ├── plugin-harness.md   原 HAR 与 BPL 实施清单
│   ├── features-integration.md 五模块的业务接口与集成顺序
│   ├── prompt-assembly.md  提示词组装专项设计
│   ├── decisions.md        决策记录（只追加，可带决策日期）
│   ├── module-boundaries.md 早期业务边界与影响范围
│   ├── evaluation-plan.md  最终测评方案（功能完成后执行）
│   ├── agent-evaluation.md 同模型配对评测提案
│   ├── evaluation/         离线报价样例、验收和报告约定
│   └── runtime-events.md   迁移存根，内容见 spec/
├── tasks/                # 每日任务规则、历史存档与新增的本地台账
│   └── README.md
├── fix/                  # 活文档：缺陷与待优化项
│   └── README.md           编号、现象、位置、证据、状态（不含解决方案）
├── history/              # 快照：阶段记录与交接
│   ├── log-YYYYMMDD-<topic>.md
│   ├── handoff-YYYYMMDD-<topic>.md
│   └── archive/            2026-11-21 之前的记录，只读
└── reports/              # 快照：验收与评测
    ├── day4-public-eval.md
    ├── day6-public-eval.md
    ├── 20261113-bash-alignment.md
    ├── 20261115-skills-first-day.md
    ├── 20261122-skills-boundary.md
    ├── 20261122-skills-live.md
    └── 20261122-skills-mapping.md
```

## 5. 维护约定

- 文档新增、移动或改名时，同步更新本页索引、正文相对链接、项目 README 与全局规则中的入口。
- 活文档不写日期；需要记录“哪天做了什么”时写进当天台账，不写进 product/spec/design。
- 决策记录只追加：改变旧决定时新增一条并注明取代关系，不改写原文。
- 审核与提交登记写进 `tasks/`；历史快照保持当时结论。
