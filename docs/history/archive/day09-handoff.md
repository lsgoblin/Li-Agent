# Day 9 收尾交接 · 2026-11-10

快照时间：2026-11-10 23:39 起核对（Asia/Shanghai）。仓库 `D:\test\coding-agent`，分支 `main`，实际 HEAD `eac8c398a3b77277d04499fb844653d4bfde5461`；暂存区为空。此次只整理收尾与交接，未改变产品代码、运行测试/API、commit 或 push。工作区包含已知独立文档和新的计划/收尾文档，不要求 clean 后才能继续。

## 1. 当前结论与必读顺序

读取 [.AGENTS.md](../../../.AGENTS.md) → [每日任务规则](../../tasks/README.md) → [11-10 收尾台账](../../tasks/20261110-tasks.md#14-当日收尾与交接) → [11-11 提前计划](../../tasks/20261111-tasks.md) → [路线图](../../product/roadmap.md)与[功能清单](../../product/features.md)，再核对 Git、实际配置和相关源码。

- 11-10 最小产品交付及接口/配置整理、403 排障已获审核并提交。01～05、07～10 共 9 项已完成；06 旧交接、11 明日排期和12 本次收尾交接为文档，交付待审核、未提交，分别记录，不称所有事项均已审核。
- 06 的开工前快照已由本文件接替；旧文件保留当时事实，不覆盖其中原始结论，也不把旧待办重新执行。原交接见 [day8-20261110-handoff.md](day08-20261110-handoff.md)。
- 11-11 六项均为用户指定的提前计划，**尚未实施**。先做 20261111-01，再推进输出/工具缩略 → 斜杠菜单 → 选定模型兼容/切换 → 自然语言审批 → 综合验收。初估 6～9.75 有效小时，可用工时未记录，开工重估，不保证一天完成。
- 产品总表仍为 45 项复刻功能：19 可用、17 有基础、9 未实现；LOCAL-01 另计。11-11 新子任务不等于功能已经实现，不改父级状态或完成率。

## 2. 已提交基线与验收

| 提交 | 日任务/实际交付 | 验收口径 |
| --- | --- | --- |
| `03d81ed` | 01～05：预配置模型显式切换、安全续跑、请求缓存/执行片段指标、CLI 底栏及文档 | 完整离线 410 passed / 60 deselected；本地 HTTP 403 边界＋真实 GLM-5.3-Flash 读取验证文件后完成原任务，再选回 DeepSeek-V4.1-Flash 追问，重开一致；最终模型显示专项 38 passed / 1 deselected |
| `dc67532` | 07：提取 OpenAI Chat Completions 通用适配器，曾保留旧兼容入口 | 完整离线 423 passed / 60 deselected；真实正文/usage、工具调用与回传、提前关闭、断流、取消 5 passed；此提交的旧兼容策略随后被移除 |
| `eac8c39` | 08～10：删除 deepseek.py/旧配置及默认连接值，测试调用方显式配置；代理排障说明与台账提交 | 删除后的完整离线 428 passed / 60 deselected，真实接口检查 5 passed；代理与直连真实对比、正常适配器及 CLI 成功，详见下一节 |

以上是当天已记录的结果，**不是本次收尾重跑**。详细失败、修复、专项与边界见 [Day 9](day09-log.md)。中途曾发现已完成 resume 增写日志、新配置测试污染环境，均修复并复验，不能把原失败删掉或合并成“首次全通过”。

可用的本地产物已核对存在，均在 Git 忽略目录 `evals/results/20261110/`：`acceptance.json`、`compatible-live.txt`、`agent-only-live.txt`、`proxy-comparison.json`、`proxy-fix.json`、`proxy-fixed-cli.txt`。原会话和验证文件保留，不作为公开报告或提交内容。最后离线完整命令：

```powershell
uv run --extra dev pytest -q -k 'not live and not executes_real_task'
```

纯文档接续不需要再次请求模型。只有实施变化、失败或未解决风险需要时，再做适用检查；不要反复跑 API 仅为重复已知成功。

## 3. 当前实现与运行环境

- 实际模型入口是 `src/agent_ai/openai_compatible.py`，`deepseek.py` 已删除。Config 构造要求 api_key/base_url/model，启动只读取 **AGENT_API_KEY、AGENT_BASE_URL、AGENT_MODEL**，三项缺失/空白即报错；没有 DeepSeek 默认地址/模型，也不兼容旧 DEEPSEEK_* 配置。不要按旧交接恢复已删除的模块或变量名。
- `/model` 查看已配置候选，`/model 名称` 只保存选择，`/resume` 才请求原会话。保存选择与实际请求分开记录；切换不清历史或重置原轮步数上限，也不绕过审批/未决工具保护。候选须由当前配置允许，不假定所有服务目录中的模型都已可用。
- 用量按实际主请求及摘要请求另存；prompt 是含缓存的输入合计，R/W 单列，只有字段完整才计算未缓存输入。最近 CH 取最近主请求。缺失字段显示未知，执行耗时/TPS 是本次片段并包含工具等待，恢复前后不拼造完整轮次耗时。
- 配置元数据核对：当前 `.env` 的 AGENT_* 三项齐全，模型 `DeepSeek-V4.1-Flash`，主机 `agi.tongji.edu.cn`；旧配置名已移除。**不在交接复制密钥或完整 .env**，下一次仍以实际配置为准。
- 真实故障已定位：同一模型/密钥/请求，继承 Windows 系统代理 127.0.0.1:7897 返回 HTTP 403、“当前网络环境不支持”，直连返回 200。即使没有代理环境变量，SDK 仍会读取 Windows 系统代理，不能单凭环境变量为空就排除代理。
- 本地 `.env` 已加入 `NO_PROXY=agi.tongji.edu.cn`，其他目标仍用原代理，未关闭系统代理或更改全局环境。正常生产适配器复验成功，真实 CLI `exit_code=0 / stop_reason=done / OK`。重启原 chat 才会加载文件；同名进程环境变量优先，换端点后按实际网络条件核对，不能推断所有端点都应直连。
- 当前 SDK 的实际 HTTP 依赖是 **httpx2**（SDK 3.40.0），不是独立 httpx；排障先读已安装源码/依赖，不因旧文档名字另装客户端。
- 本机正常启动：在仓库目录执行 `uv run coding-agent chat`，按需显式指定工作区。`TERM=dumb` 使用简化输入；ANSI 终端可设 `TERM=xterm-256color` 显示底栏，`PYTHONIOENCODING=utf-8` 用于 UTF-8 捕获。不要在接续时自动恢复用户失败会话或重放工具。

## 4. 未提交内容及必须保留的独立改动

本次快照完成后，预期工作区如下；真正接续时仍以 `git status` 为准：

```text
 M README.md
 M docs/README.md
 M docs/history/day09-log.md
 M docs/product/features.md
 M docs/product/roadmap.md
 M docs/tasks/20261109-tasks.md
 M docs/tasks/20261110-tasks.md
 M docs/tasks/README.md
?? docs/Notes/
?? docs/history/day05-handoff.md
?? docs/history/day06-handoff.md
?? docs/history/day07-handoff.md
?? docs/history/day08-20261110-handoff.md
?? docs/history/day09-handoff.md
?? docs/tasks/20261111-tasks.md
```

| 范围 | 内容与处理 |
| --- | --- |
| 原有独立文档 | README 的 Pi 参考段落、历史导航 hunk，docs 导航的历史补充、11-09 后续计划、每日规则提前排期条款、Day 5～8 交接、Notes 和截图；不覆盖、清理或自动纳入功能提交 |
| 同一文件中的混合内容 | 11-10 台账工作区保留完整提前计划和任务 06，而已提交版本曾只选择本轮交付段落；README/docs 导航也有逐 hunk 提交历史。文件仍显示 modified 不代表产品代码未提交，后续必须按实际 diff 选择 |
| 新的明日计划 | 20261111-tasks.md、UI-03.2/UI-04.3/UI-05.2/LOCAL-01.3 路线定义、功能验收扩展、任务 11 和导航；均未提交，不能仅从 HEAD 判断计划不存在 |
| 本次收尾 | 本快照、任务 12/收尾汇总、Day 9 追加、当前导航/元数据核对；纯文档，交付待审核、未提交 |
| 本地配置与证据 | `.env`、会话/日志及 evals/results 为本地产物；不能为让 Git clean 而提交或删除 |

暂存区为空，`src/`、`tests/` 无未提交差异。之前三次提交只包含当时授权的范围，授权不自动扩展到当前新文档。不 `git add .`、reset、clean，不改写历史；当前请求未授权新 commit/push。

## 5. 剩余工作与下一步

### 5.1 下一次从 20261111-01 开始

1. 重读规则、当前 Git、[明日计划](../../tasks/20261111-tasks.md)及[原建议](../../Notes/1110-优化建议.md)/截图，确定有效工时、真实可访问的两个模型、thinking 默认展开方式、工具行数上限、菜单按键及审批最小语法。
2. 复用现有 Rich/prompt_toolkit、COMMANDS、通用流、应用与存储，不复制主循环。当前已有字符截断、`--verbose-tools` 和显式切换；尚无独立 thinking 展示、自动命令菜单或免抄标识的自然语言审批。
3. 自然语言审批尚未实现，当前仍用 `/approve <审批标识>`。新入口必须继续核对请求/会话/命令/工作区、真实用户决定及 DENY 边界，不允许模型替用户授权，不能用截图中的“永久删除”文案放行拒绝操作。
4. 每小步验收后同步台账与产品文档，审核及提交分别记录。不以明日计划作为今天已实施功能，不把旧任务改名重复交付。

### 5.2 未覆盖和未排期边界

- 真实代理 403 与直连修复已验证；“真实 403 后切换备用模型再续跑”未额外联验。原切换验收是本地 403＋真实备用继续，两个事实不能混写。
- 真实缓存字段目前只核实 cached_tokens=0，写入未报告，created_cache_tokens 语义未知；正缓存命中、可靠写缓存、成本、模型窗口均未验证。
- Windows PTY 已观察底栏和中止，中文多行/窄屏有自动化输入检查；独立 Windows Terminal 拖动缩放、长时间流式视觉验收及完整真实摘要/取消矩阵仍未覆盖，60 项未运行检查如实保留。
- 当前真实模型经同一兼容中转服务，不算所有提供商适配完成。完整目录、推理级别、OAuth/跨端点凭据、多提供商差异，以及 SES-03.5、SES-04.3、RUN-03.2/TOOL-06.2 等继续按路线图留待安排。
- 当前没有阻塞纯文档收尾或开始设计核对的外部条件；模型权限/可用性和可用工时是开工调查项，遇到真实依赖时登记阻塞/变更，不伪造验收。

本 session 的 Basic Memory 读写工具不可用；工程决定 D11～D13 已在[仓库决策记录](../../design/decisions.md)保存，未声称同步到知识图谱。以仓库及实际 Git 为接续依据。

## 6. 可粘贴的接续指令

> 继续 D:\test\coding-agent。先读 .AGENTS.md、docs/history/day09-handoff.md、docs/tasks/README.md、docs/tasks/20261110-tasks.md 的收尾段和 docs/tasks/20261111-tasks.md，再核对 Git、路线图、功能清单与当前配置。交接基线 main / eac8c39，暂存区为空；11-11 计划与新收尾文档尚未提交，保留混合文档 hunk、Notes 和独立旧交接。从 20261111-01 核对开始，再按输出/缩略→斜杠菜单→模型兼容/切换→自然语言审批→验收推进；未来日期未到时不把提前计划当作已开工。只用 AGENT_* 三项，deepseek.py 已删除，当前主机 NO_PROXY 直连已有真实证据。既有切换/指标/代理排障不重复开发，审批/未决工具保护、预算与历史保持；未知用量不补零，真实模型验收不使用伪造响应。每步更新台账，用户审核后按相应授权提交，不 push。

收尾文档检查通过：9 份文档 187 处本地链接、交接锚点、UTF-8/围栏、密钥过滤、12 个日任务编号及状态（9 已完成、3 文档待审核）、11-11 六项待开始和 45 项功能汇总一致；HEAD 仍为 eac8c39，暂存区为空，src/tests 无差异。本次未运行产品测试/API。
