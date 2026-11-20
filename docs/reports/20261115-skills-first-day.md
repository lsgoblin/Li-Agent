# Skills 首日交付与验证（2026-11-15）

范围：[20261115-01～06](../tasks/20261115-tasks.md)，属于 EXT-01.1 及 CTX-03.2/CTX-04.1 的 Skills 子集。已实现首日基础链路，2026-11-20 获用户审核；未 commit/push。官方父级状态与 45 项统计保持，11-16/17 剩余范围仍待开始。

## 实现与边界

| 日任务 | 实现位置 | 实际交付 |
| --- | --- | --- |
| 15-01 | `src/coding_agent/core/skills.py` | Skill/诊断、UTF-8/BOM、安全 YAML、正文分离；缺名称回退目录，空描述拒绝，名称/描述规范问题警告 |
| 15-02 | `config.py`、`core/skill_settings.py`、`cli/main.py` | 路径数组、可重复 --skill、自动发现/显式命令开关、仅本次/持久化信任；项目不能自授信任 |
| 15-03 | `core/skills.py` | 有界确定扫描、真实路径去重、同名首个保留、技能根截断递归及基础诊断 |
| 15-04 | `core/tools/read.py`、`registry.py` | 外部技能资源只读授权、路径/身份重核对、分页/二进制/超限反馈；edit/write 和 Bash 权限不变 |
| 15-05 | `core/prompt.py`、`app.py` | 初始目录仅名称/描述/位置，XML 转义、隐藏技能、按需 read，计入已有输入预算 |
| 15-06 | `app.py`、`cli/chat.py`、`run_input.py` | 共享显式展开；完整正文、原始输入、来源/路径/指纹冻结在一次用户消息中；未知/失败/超预算不新增消息 |

未增加依赖，不修改 agent_core/agent_ai，不引入另一套 Agent 循环或通用扩展框架。工作区已有 retry、默认 80 步及其测试/显示修改仍为独立内容。

默认来源为用户 `~/.coding-agent/skills`、`~/.agents/skills`，可信项目的 `.coding-agent/skills` 和 cwd 至 Git 根的 `.agents/skills`。无 Git 时祖先扫描止于 cwd。未默认导入 Codex/Claude 目录。资源冲突按 CLI → 项目配置 → 项目自动来源 → 用户配置 → 用户自动来源，首个名称保留；这依据 Pi 应用层 resource-loader/package-manager 排序核对，不直接套用其独立 loadSkills 的默认顺序。

单文件 256 KiB、frontmatter 32 KiB、发现累计 16 MiB、10000 条目、32 层、512 个技能；外部附属文本 1 MiB。超过边界明确诊断，不把截断正文当作完整加载。目录和展开消息使用现有保守 UTF-8 字节估算预算，不声称是模型 tokenizer 或窗口上限。

对 SKILL.md 授权其技能目录内资源；直接 `.md` 仅授权文件自身，防止顺带开放整个用户目录。读取时核对入口、真实路径及目录/文件身份，拒绝越界链接及目录联接替换。资源授权是 read 白名单，Bash 仍可访问操作系统可访问的位置，其初始目录及 ASK/DENY 规则不构成文件系统沙箱。

## 实际验证与失败

原始证据均在 Git 忽略目录 `evals/results/20261115-skills/`；原始会话和请求只在本地，不纳入提交。

- 解析专项 19 passed；配置及原 Config 31 passed；读取/配置/发现阶段 24 passed、1 skipped。Windows 没有符号链接创建权限，该项跳过；Windows junction 替换拒绝另有真实本地检查。权限拒绝为本地故障注入。
- 读取测试首轮 3 failed/17 passed：新增断言误写 `ToolResult.success`，修正为现有 `ok` 后通过。没有改产品结果或放宽权限断言。
- Skills 集合中间轮 40 passed/1 skipped；公共入口、规则、读取和会话相关中间轮 97 passed/3 deselected。最终全量本地 **585 passed、1 skipped、55 API deselected**，见 `local-final.txt`。
- 全量本地首轮 `local-full.txt`：582 passed、1 failed、1 skipped、55 API deselected。失败为现有测试的 `_execute` 故障注入桩未接收新 `skill_catalog` 参数；更新桩签名并断言目录已传入，保留原“执行前完整落盘”断言。API 按 `api_config` fixture 依赖排除，名单在 `api-deselected.json`，不用名称筛选冒充 API 分类。
- 最后补充追问固定历史预算拒绝及同路径重建目录撤权；调用/读取/CLI 局部复验 12 passed。未知/超预算不建新会话、不改旧日志，恢复不使用修改后的磁盘正文；这些是本地数据边界检查，不充作真实模型通过。

真实模型：DeepSeek-V4.1-Flash（读取实际请求记录，未输出端点或凭据）。

真实 API 失败分别保留：

1. `api-first.txt`：2 failed。初次工作区在仓库忽略目录内，继承开发规则；显式技能也因位于未信任项目范围而拒绝。自动任务虽产生回执，但初始请求无目录，断言正确拦住假成功。此轮不计 Skills 能力通过。
2. `api-isolated.txt`：2 failed。移至仓库外后，两条链路均读取正确资源并产生精确产物，但模型额外调用 Bash 的 `od`/`ls` 验证文件，不满足测试的“全程无 Bash”断言。此行为不是加载器执行脚本；仍按该轮验收失败保留。
3. `api-explicit-tools.txt`：2 passed、0 failed、0 skipped。把测试请求明确为“仅使用 read/write，不调用 Bash”，保持全部原断言及原 fixture 内容。自动链路 5 个主请求，轨迹 read(SKILL.md) → read(reference) → write → read；显式隐藏链路 4 个主请求，轨迹 read(reference) → write → read。初始系统请求无正文/引用标记，隐藏目录为空；精确产物和保存历史独立核对通过。
4. `cli/result.json`：仓库外独立工作区真实 `python -m coding_agent run /skill:receipt … --no-stream`，进程退出码 0，产物精确匹配。stdout/stderr、原始会话及工作区副本在 `cli/`。这是重定向 CLI 证据，不是原生窗口视觉验收。

最终两条 API 的通过证据目录：`auto/8c8cacb8d227430cb7da5ceb3797b7f1/`、`explicit/345b9eade62c48239dc8e4f731ef67ae/`。文件内容均为 `SKILLS-REF-CEDAR-729|QX-204` 加一个换行。自动累计输入/输出 7609/426，显式 5570/441，按服务实际 usage；不估算金额，不据一次通过承诺模型每次自动选择可靠。

## Pi 差异与后续

- 参照 HEAD `335263283d0a91da6834f4b29b01fbeb0d2f87ad`；Pi 只读，其 sdk.ts 和未跟踪文件本地差异未使用为默认行为，也未运行其脚本/配置。
- 无 Git 的项目祖先范围止于 cwd，较 Pi 的文件系统根扫描更窄。显式 `.md` 附属读取范围更窄，外部共享资源需单独授权。
- 配置仅实现 Skills 所需 JSON 子集：项目路径数组覆盖用户数组，CLI/环境额外路径追加；未实现 Pi 包资源及通用资源筛选表达式。项目不能提升信任，allowed-tools 不授予权限。
- 无效类型/解码/预算边界明确拒绝。未知技能或展开失败保留输入并停止，区别于 Pi 原文透传回退。
- 原始命令保存在展开用户消息的 `<original_input>` 中，正文及来源/指纹一并冻结。尚未增加独立结构化会话记录或专用历史展示；16-04 承接历史导入导出、分支、取消/故障和队列完整矩阵。
- 完整忽略/冲突矩阵、技能列表/补全、刷新一致性、完整历史/队列语义由 [11-16](../tasks/20261116-tasks.md) 承接；长正文真实 API、ASK/批准/拒绝/取消与 Skills 联验、多轮恢复、40/80 列、原生窗口、POSIX/WSL 专项及最终 12 点映射由 [11-17](../tasks/20261117-tasks.md) 承接。未覆盖项不计通过。

交付保持 main/beb7e66、暂存区为空；本次不提交，不 push。审核和提交分别登记。

审核登记（2026-11-20）：用户确认 20261115-01～06 审核通过，认可本报告记录的实际交付与适用证据；未覆盖项不因审核销项，仍由 11-16/17 承接。

提交登记（2026-11-20）：本报告随三日台账与 `.AGENTS.md` 提交闸门调整一并提交，见 [20261120-03](../tasks/20261120-tasks.md#20261120-03)；提交哈希以 Git 记录为准。

最终自审补强：发现阶段使用已核对的真实文件路径读取，并在加入目录前复查来源入口及身份，防止扫描中替换来源。补充该边界后 Skills 本地专项 **46 passed/1 skipped**（skills-final-guard.txt），全量 585 的记录为补强前快照，两者分开登记；普通发现/调用链路未变化，未重复请求 API。
