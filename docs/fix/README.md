# 缺陷与待优化项

本文件统一记录当前已知缺陷、待优化项与已知限制的事实、位置、证据和状态。**只记事实，不写解决方案、不写修复建议、不写排期承诺。**

- 编号 `FIX-NNN` 只增不改；状态变化原地更新，保留首次发现日期。
- 每条只写：现象、证据/复现、位置、影响、状态。
- 完整证据仍留在对应报告或台账，本文件只做引用，不复制报告正文。
- 修复完成后把状态改为“已修”，证据写进报告或台账，**不删除条目**；结论被推翻时新增条目说明，不改写旧结论。

状态取值：`未修` / `待修` / `已修待验证` / `已修` / `已知限制` / `不修（附依据）`。

## 汇总

| 编号 | 类型 | 标题 | 发现日期 | 状态 |
| --- | --- | --- | --- | --- |
| [FIX-001](#fix-001) | 缺陷 | 会话日志体积随步数平方增长 | 2026-11-23 | 已修 |
| [FIX-002](#fix-002) | 优化项 | 快照内 `recent_actions` 重复保存工具参数 | 2026-11-24 | 已修 |
| [FIX-003](#fix-003) | 缺陷 | CLI 未完成误报退出码 2，审批决定提示不清 | 2026-11-22 | 已修 |
| [FIX-004](#fix-004) | 缺陷 | `context_overflow` 后无可用恢复路径 | 2026-11-23 | 已修 |
| [FIX-005](#fix-005) | 缺陷 | `diagnose` 对 `context_overflow` 的恢复提示与实际不符 | 2026-11-23 | 已修 |
| [FIX-006](#fix-006) | 已知限制 | 输入预算按字节估算，与模型 token 窗口不对应 | 2026-11-23 | 已知限制 |
| [FIX-007](#fix-007) | 缺陷 | 审批详情移出视口、长参数展开仍省略中段 | 2026-11-11 | 已修 |
| [FIX-008](#fix-008) | 已知限制 | 重定向输出中文乱码（捕获端） | 2026-11-22 | 已知限制 |
| [FIX-009](#fix-009) | 优化项 | 会话无保留期与归档机制 | 2026-11-23 | 已修 |
| [FIX-010](#fix-010) | 缺陷 | 独立终端下 chat 工具块重绘错位、历史重复出现 | 2026-11-25 | 已修 |
| [FIX-011](#fix-011) | 缺陷 | Ctrl+O 展开后工具块内残留旧单元格 | 2026-11-25 | 已修 |
| [FIX-012](#fix-012) | 已知限制 | 单次模型响应触顶后，建站任务在写入源码前停止 | 2026-12-10 | 已知限制 |
| [FIX-013](#fix-013) | 缺陷 | 浅色终端的 Markdown 行内代码显示黑底 | 2026-12-12 | 已修 |
| [FIX-014](#fix-014) | 缺陷 | 自动摘要来源超出预算后未生成历史摘要 | 2026-12-13 | 已修 |
| [FIX-015](#fix-015) | 已知限制 | 截断后的彩色终端输出经转义仍超过输入预算 | 2026-12-13 | 已修 |
| [FIX-016](#fix-016) | 缺陷 | 基础配置自动限制单次输出为 4,000 | 2026-12-15 | 已修 |
| [FIX-017](#fix-017) | 缺陷 | 交互式 run、resume 和 approval 遇到 Bash 审批直接退出 | 2026-12-15 | 已修 |
| [FIX-018](#fix-018) | 缺陷 | npm 安装命令简写与全称的审批分类不同 | 2026-12-15 | 已修 |
| [FIX-019](#fix-019) | 性能 | Live 每片重排全部历史 | 2026-12-16 | 已修 |
| [FIX-020](#fix-020) | 性能 | 恢复后丢失主请求前缀计量 | 2026-12-16 | 已修 |
| [FIX-021](#fix-021) | 缺陷 | 参数未拼完时断流缺少阶段证据 | 2026-12-16 | 已修 |
| [FIX-022](#fix-022) | 已知限制 | 任务限定项目内写入时 Bash 仍能写到外部 | 2026-12-16 | 已知限制 |
| [FIX-023](#fix-023) | 测试缺陷 | macOS 下两项终端按键测试与剪贴板空图测试失败 | 2026-12-18 | 已修 |
| [FIX-024](#fix-024) | 缺陷 | 切换工作区后沿用原项目配置和一次性授权 | 2026-12-18 | 已修 |
| [FIX-025](#fix-025) | 缺陷 | 借入的项目扩展在持久授权撤销后仍提供工具 | 2026-12-18 | 已修 |
| [FIX-026](#fix-026) | 缺陷 | 激活回调抛出取消异常时未调用清理回调 | 2026-12-18 | 已修 |
| [FIX-027](#fix-027) | 缺陷 | 跨工作区重建时覆盖 SDK 显式重试设置 | 2026-12-18 | 已修 |
| [FIX-028](#fix-028) | 缺陷 | 规划模式工具清单出现受限命令名 | 2026-12-21 | 已修 |
| [FIX-029](#fix-029) | 缺陷 | 截图输出目录与图片工具可读范围不一致 | 2026-12-21 | 已修 |
| [FIX-030](#fix-030) | 缺陷 | 同批不同参数的工具失败触发无进展停止 | 2026-12-21 | 已修 |
| [FIX-031](#fix-031) | 缺陷 | 最终正文为空仍标记成功 | 2026-12-21 | 已修 |
| [FIX-032](#fix-032) | 缺陷 | 普通 Chat 重复显示工具卡片，最终答复滚出可视区 | 2026-12-21 | 已修 |
| [FIX-033](#fix-033) | 缺陷 | 隔离浏览器合法 302 导航失败 | 2026-12-21 | 已修 |
| [FIX-034](#fix-034) | 缺陷 | 轮次结束时替代注册表缺少清理方法 | 2026-12-21 | 已修 |
| [FIX-035](#fix-035) | 缺陷 | 搜索旧凭据复用和转义回显 | 2026-12-21 | 已修 |
| [FIX-036](#fix-036) | 缺陷 | 搜索引用在链接中间截断 | 2026-12-21 | 已修 |
| [FIX-037](#fix-037) | 缺陷 | 抓取遗漏重复响应头中的禁止缓存指令 | 2026-12-21 | 已修 |
| [FIX-038](#fix-038) | 缺陷 | 调用预算用尽后不能主动关闭浏览器 | 2026-12-21 | 已修 |
| [FIX-039](#fix-039) | 缺陷 | 无效 Attach 丢失当前浏览器上下文 | 2026-12-21 | 已修 |
| [FIX-040](#fix-040) | 缺陷 | 拒绝表单导航后下一次打开合法页面失败 | 2026-12-21 | 已修 |
| [FIX-041](#fix-041) | 缺陷 | 隐藏容器中的嵌套样式使正文提取异常 | 2026-12-21 | 已修 |
| [FIX-042](#fix-042) | 缺陷 | HEAD 请求按实体长度误报超限 | 2026-12-21 | 已修 |
| [FIX-043](#fix-043) | 缺陷 | 浏览器导航超时仍有在途请求 | 2026-12-21 | 已修 |
| [FIX-044](#fix-044) | 测试缺陷 | Bash 中断夹具找不到 python，未等到启动标记 | 2026-12-21 | 已修 |
| [FIX-045](#fix-045) | 缺陷 | Bash 与搜索子进程继承宿主凭据变量 | 2026-12-22 | 已修 |
| [FIX-046](#fix-046) | 缺陷 | 单端点配置更改地址后可以直接追加旧会话 | 2026-12-22 | 已修 |
| [FIX-047](#fix-047) | 缺陷 | 扩展入口变化后旧的已绑定调用仍然有效 | 2026-12-22 | 已修 |
| [FIX-048](#fix-048) | 缺陷 | 运行时摘要提示变化导致冻结输入与原用量不匹配 | 2026-12-22 | 已修 |
| [FIX-049](#fix-049) | 缺陷 | 连接中断后额外发出未计入预算的 GET | 2026-12-22 | 已修 |
| [FIX-050](#fix-050) | 缺陷 | 递归搜索返回应用停用标记内容 | 2026-12-22 | 已修 |
| [FIX-051](#fix-051) | 缺陷 | 搜索返回多硬链接文件正文 | 2026-12-22 | 已修 |
| [FIX-052](#fix-052) | 测试缺陷 | 临时路径较长时审批面板的整行断言失败 | 2026-12-22 | 已修 |
| [FIX-053](#fix-053) | 测试缺陷 | macOS 临时路径影响凭据与 RPC 测试断言 | 2026-12-23 | 已修 |
| [FIX-054](#fix-054) | 缺陷 | 初始化和用户默认模型接受空 ID | 2026-12-23 | 已修 |

---

<a id="fix-001"></a>
## FIX-001 会话日志体积随步数平方增长

- 类型：缺陷
- 发现日期：2026-11-23（`ee68792d`），2026-11-24 复现（`06619334`）
- 状态：已修，见[合成负载与恢复验证](../history/log-20261127-session-persistence.md)

**现象**：单个会话 JSONL 文件随步数近似平方增长。实测 `.agent-sessions/ee68792da3944791a11ee62e483052e8.jsonl` 为 49.28 MB（80 步 / 168 条消息），`.agent-sessions/06619334431347b693cc4c9f328165d4.jsonl` 为 92.26 MB（136 步 / 289 条消息）。

**证据**：两份文件的 `state` 记录分别占 99.6% 和 99.7%；末快照只有 0.51 MB 和 0.59 MB；按记录字节统计，重复的历史内容约占全文件 99%。

**位置**：基线 `98be4cf` 的 `src/coding_agent/core/session.py`（`append_step` 及其他追加路径）和 `src/coding_agent/app.py`（每步 checkpoint 调用）。

**影响**：磁盘占用随会话变长快速上升；每次 `append_step` 先 `_read` 整个文件再追加，落盘路径耗时随文件增大而增加（上述 92 MB 会话累计读取量约 GB 级）。

<a id="fix-002"></a>
## FIX-002 快照内 `recent_actions` 重复保存工具参数

- 类型：优化项
- 发现日期：2026-11-24
- 状态：已修，见[签名与旧日志兼容验证](../history/log-20261127-session-persistence.md)

**现象**：每份快照的 `recent_actions` 保存完整工具参数（bash 命令全文、write 文件内容），同一份内容在 `messages` 与 `recent_actions` 中各存一遍。

**证据**：`06619334` 末快照中 `recent_actions` 164.1 KB，占该快照 28%；其中 bash 125 条 104.9 KB、write 5 条 47.4 KB、edit 4 条 2.4 KB。

**位置**：基线 `98be4cf` 的 `src/agent_core/state.py`（`recent_actions` 字段和 `record_action`）；`src/agent_core/loop.py` 中 `record_action` 的调用处。

**影响**：与 FIX-001 叠加，进一步放大每份快照体积。

<a id="fix-003"></a>
## FIX-003 CLI 未完成误报退出码 2，审批决定提示不清

- 类型：缺陷
- 发现日期：2026-11-22
- 状态：已修

**现象**：基线 `98be4cf`（Typer 0.27.3）复验，审批取消或审批后任务暂停、分支摘要失败、手动压缩摘要失败均返回 2。审批已有 `stop_reason` 字段，取消缺少明确提示。分支摘要与压缩均已有未完成提示，分支 ID 先于摘要结果输出。

**证据**：首次发现见 [Skills 实测报告第 4 节](../reports/20261122-skills-live.md)。修复后的 [会话 CLI 离线回归](../../tests/coding_agent/test_session_cli.py) 验证三条命令正常成功返回 0、未完成返回 1、配置或参数错误返回 2，并覆盖原因、输出顺序、模拟凭据脱敏和审批暂停状态。

独立审核复现两项缺口：三条命令回显了去除首尾空格后的合成凭据；合法配置下 `compact` 的摘要请求超预算返回 2。返修后的离线回归覆盖带空格的合成凭据、超预算返回 1 且保留原会话记录、存储错误返回 2。

**位置**：基线 `src/coding_agent/cli/main.py` 三个命令在捕获 `RuntimeError` 的 `try` 块内触发 `typer.Exit(code=1)`。锁定版本的 `typer.Exit` 继承 `RuntimeError`。

**影响**：脚本将业务未完成识别为配置或参数错误。审批取消后，操作者只能从状态字段判断会话仍暂停。

<a id="fix-004"></a>
## FIX-004 `context_overflow` 后无可用恢复路径

- 类型：缺陷
- 发现日期：2026-11-23
- 状态：已修

**现象**：当最新一组工具结果单独超出输入预算时，会话停在 `context_overflow`：`resume` 立即复现溢出；`compact` 报“没有新增的可压缩历史”；`fork` 报“会话尚未完成”；提交新消息被 `next_turn` 守卫拒绝。

**证据**：`docs/reports/20261123-context-exhaustion.md` 场景 A 与 A2～A5。复验见 [阶段记录](../history/log-20261127-context-recovery.md)。

**位置**：`src/coding_agent/core/context.py`（`compact` 在最新组超预算时抛 `OverflowError`）；`src/agent_core/loop.py:141`（映射为 `context_overflow`）。

**影响**：会话成为死局，只能另开会话；原始历史与已产生的工具结果仍留在文件中。

<a id="fix-005"></a>
## FIX-005 `diagnose` 对 `context_overflow` 的恢复提示与实际不符

- 类型：缺陷
- 发现日期：2026-11-23
- 状态：已修

**现象**：`diagnose` 在 `context_overflow` 状态下输出“可尝试 resume”，但 `resume` 只会立即复现同一溢出。

**证据**：`docs/reports/20261123-context-exhaustion.md` 第 5 节第 2 条。独立审核另复现了两种失效建议，即超预算来源为调用参数且工具结果正文很短，以及诊断时指定自定义会话目录。复验见 [阶段记录](../history/log-20261127-context-recovery.md#2026-11-28-审核返修)；2026-12-05 在精确主线 `787b236` 复核短结果、自定义目录与特殊字符并通过，见 [FIX-005 复验](../history/log-20261205-fix005-verify.md)。

**位置**：`src/coding_agent/cli/render.py:91`（`context_overflow` 原因文案）、`src/coding_agent/cli/render.py:121-122`（`can_try_resume` 提示）。

**影响**：诊断文案引导用户走一条必然失败的恢复路径。

<a id="fix-006"></a>
## FIX-006 输入预算按字节估算，与模型 token 窗口不对应

- 类型：已知限制
- 发现日期：2026-11-23
- 状态：已知限制

**现象**：`estimate_prompt_tokens` 返回 UTF-8 字节数加封装余量，不是 token 数；中文密集内容约为 2 字节/token。首次记录时的配置 `AGENT_CONTEXT_TOKEN_BUDGET=1000000`、`AGENT_MAX_OUTPUT_TOKENS=393216`、`AGENT_CONTEXT_SAFETY_MARGIN=4000`，对应 `input_budget=602784` 字节。

**证据**：`docs/reports/20261123-context-exhaustion.md` 第 3 节及[独立样本对照](../reports/20261214-token-calibration/README.md)。前缀变化后仍有估算误差，其他模型和真实图片计量未覆盖。

**位置**：`src/coding_agent/core/context.py`（`estimate_prompt_tokens`）；`src/coding_agent/config.py`（预算计算）。

**影响**：“预算内”不保证“模型窗口内”；超出真实窗口时以 `model_error` 失败，而不是 `context_overflow`。

<a id="fix-007"></a>
## FIX-007 审批详情移出视口、长参数展开仍省略中段

- 类型：缺陷
- 发现日期：2026-11-11
- 状态：已修，见 `d8031d9` 和[合并后复验](../history/log-20261222-mcp-approval.md)（2026-12-05 在当前主线复现并返修；登记 20261111-13/14、20261205-05）

**现象**：80×24 PTY 下首次输入批准短语后，审批详情与提示随 Transcript 重绘移出当前视口；长参数在 Ctrl+O 展开后仍省略中段。

**证据**：`docs/history/archive/day10-log.md:51`；复现与返修记录见 [2026-12-05 FIX-007 审批视口与长参数](../history/log-20261205-fix007-approval-viewport.md)。

**位置**：`src/coding_agent/cli/chat.py`、`src/coding_agent/cli/transcript.py`、`src/coding_agent/cli/render.py`（审批展示相关路径）。

**影响**：用户在批准前无法完整核对命令参数与绑定信息。

<a id="fix-008"></a>
## FIX-008 重定向输出中文乱码（捕获端）

- 类型：已知限制
- 发现日期：2026-11-22
- 状态：已知限制

**现象**：输出按 UTF-8 写入，Windows 控制台按 GBK 显示，重定向或直接查看时中文呈乱码。

**证据**：`docs/reports/20261122-skills-live.md:8`；`docs/reports/20261123-context-exhaustion.md` 第 5 节第 4 条。

**位置**：捕获/显示端，不涉及落盘编码。

**影响**：不影响会话文件与产物内容；影响人眼阅读与截图证据。

<a id="fix-009"></a>
## FIX-009 会话无保留期与归档机制

- 类型：优化项
- 发现日期：2026-11-23
- 状态：已修，见 `6fceeaa` 和[合并后复验](../history/log-20261222-mcp-approval.md)。

**首次现象**：`.agent-sessions` 只有按 ID 的读写、列表与锁，没有保留期、归档或清理策略；实测 53 个会话文件共 123.4 MB，其中 3 个文件占约 99 MB。

**证据**：2026-11-23 本地统计。复核范围见[会话归档验证记录](../history/log-20261205-session-archive.md)。

**首次位置**：`src/coding_agent/core/session.py`（`list_sessions` 等方法之外无保留策略）。

**影响**：旧会话持续占用磁盘；删除需用户手工处理。

<a id="fix-010"></a>
## FIX-010 独立终端下 chat 工具块重绘错位、历史重复出现

- 类型：缺陷
- 发现日期：2026-11-25
- 状态：已修（2026-11-26 用户真实终端复验未发现问题）

**现象**：在 Windows Terminal 里的 cmd.exe 跑 chat，一次 bash 输出 200 行后按 Ctrl+O 展开，屏幕出现「你 >」提示符在上、工具块面板在下的错位；提示符上方还重复出现上一轮的「等待模型 · step=N」「运行结束 · done · 已保存」与整份工具块；面板内还有与内容无关的残留单元格（`line-178` 左侧的「6」、`line-185` 附近的「走」）。多轮对话后，历史轮次在同一屏里被再次整份画出。会话数据、工具结果与停止状态均正确。

**证据**：用户终端截图 3 张（2026-11-25 21:20 前后，Windows Terminal + `cmd.exe`，窗口 1764×964～1680×965）：① 未展开时整份工具块与两轮通知被重画两次，两个「你 >」；② Ctrl+O 展开后面板画在提示符下方，首行从 `line-173` 开始、无顶部边框，夹杂「6」「走」残留；③ 多轮（step=2～5）后历史轮次在同一屏重复出现。离线对照：单帧渲染（80/100/101 列）布局正确；连续两次 `prompt_async` 时第二帧仍重复打印第一轮已显示的 transcript 行（`line-1` 等标记在第二帧出现 26 次），见 `D:\temp\li25-verify\diag-screen.py`～`diag-screen5.py`。

**位置**：`src/coding_agent/cli/chat.py:148-158`（`area_height` 与把 transcript 区插入 prompt 布局）、`src/coding_agent/cli/transcript.py:100-113`（整份 transcript 的 `ansi_lines`/`formatted` 裁剪）；每轮对话由 `prompt_async` 重新渲染整份记录，旧帧留在终端回滚区；记录区高度随内容变化，Ctrl+O 触发的增量重绘会留下旧单元格。

**渲染序列证据**：抓取两轮 `prompt_async` 的输出流，第二帧起始序列为 `ESC[?2004h ESC[?25l ESC[0m ESC[?7l ESC[0m ESC[J`，**不含任何绝对定位**（没有 `ESC[1;1H`/`ESC[H`），随后直接绘制整份记录——即新帧从第一帧结束处的光标位置往下画，第一帧不擦除；`ESC[J` 只清光标以下区域，清不到上方的旧帧。

**影响**：长工具块（尤其展开后）与多轮对话下，屏幕出现重复历史与错位，难以按时间顺序阅读；不影响保存、恢复与工具实际结果。与 FIX-007（审批详情移出视口）同类，但触发条件是整份重画与动态高度，不是单块高度。

**复现条件**（2026-11-25 确认）：Windows Terminal + cmd.exe 可复现；与 Ctrl+O 相关；重复出现的程度看历史长度与块高，间歇发生。

**修复**（2026-11-25）：记录区改为按轮提交渲染——空闲/运行帧退出时擦除，提交下一条输入或退出 chat 时把最近一轮打印到正常滚动区；见决策 D21 与台账 20261125-06/07。全量 pytest 681 passed / 4 skipped；真实终端复验待 20261125-08。

<a id="fix-011"></a>
## FIX-011 Ctrl+O 展开后工具块内残留旧单元格

- 类型：缺陷
- 发现日期：2026-11-25
- 状态：已修（随 FIX-010 修复，2026-11-26 用户复验未发现问题）

**现象**：同上场景按 Ctrl+O 展开 200 行工具块后，块内随机位置出现与内容无关的残留字符：`line-178` 左侧一个「6」、`line-185` 附近一个「走」。截图同时显示面板顶部边框缺失，首行直接从 `line-173` 开始。

**证据**：用户终端截图（2026-11-25，1666×960，Windows Terminal + cmd.exe）；同批截图中未展开时无此现象。

**位置**：`src/coding_agent/cli/chat.py:148-158`（`area_height` 随内容变化，展开瞬间记录区高度跳变）、`src/coding_agent/cli/transcript.py:100-113`（整份 `ansi_lines` 重渲染）；高度变化与整份重画叠加时，增量重绘未覆盖旧单元格。

**影响**：展开长块时画面出现噪点，影响阅读与截图取证；不影响数据与工具结果。

**关联**：FIX-010 的帧叠加会放大本现象（旧帧单元格与新帧重叠）。

**修复**（2026-11-25）：随 FIX-010 的按轮提交渲染落地，帧不再重叠；另补 Ctrl+O 键位用例（延后提交后空闲时仍可展开）。真实终端复验待 20261125-08。

<a id="fix-012"></a>
## FIX-012 单次模型响应触顶后，建站任务在写入源码前停止

- 类型：已知限制
- 发现日期：2026-12-10
- 状态：已知限制

**现象**：用 `DeepSeek-V4.1-Flash` 从空工作区创建搬家打包管理网页。第 1 步的环境检查成功，第 2 步模型响应达到配置的 4,000 个输出 token，运行以 `model_length` 停止。该步未落盘完整助手消息或新工具调用。

**证据**：本地会话 `92166924…` 第 8–11 行记录 `max_output_tokens=4000`、`completion_tokens=4000`、请求结果 `length` 和执行停止原因 `model_length`。第二次请求耗时 28.3 秒，整轮耗时 29.9 秒。请求日志中的输入估算为 2,432 tokens，输入预算为 32,000。模型响应的截断内容和服务商的硬上限无法从该日志确认。

**位置**：`src/coding_agent/app.py` 将 `AGENT_MAX_OUTPUT_TOKENS` 的生效值传给模型适配层；`src/agent_ai/openai_compatible.py` 将其作为 `max_tokens` 发送。停止状态见[手册](../product/manual.md#10-停止状态与排障)。

**影响**：工作区在该轮结束时仍为空，未交付可启动网页，未进入浏览器验收。

**补充证据**：同名模型在兼容端点的合成分页请求中接受 `max_tokens=32000`，报告 `completion_tokens=32000` 并再次返回 `length`。[档位验收](../history/log-20261212-output-profiles.md)

普通与全屏聊天及 `resume` 的请求已省略 `max_tokens`。端点仍可在截断响应时返回 `length`。[现行预算与验收](../history/log-20261213-server-output-limit.md)

<a id="fix-013"></a>
## FIX-013 浅色终端的 Markdown 行内代码显示黑底

- 类型：缺陷
- 发现日期：2026-12-12
- 状态：已修，见[终端输出验证](../history/log-20261212-inline-code-background.md)

**现象**：在浅色终端中，聊天正文的行内代码显示为青色文字和黑色背景。

**证据**：用户截图及本地复现。默认和浅色预设均输出包含 ANSI 背景色 `40` 的行内代码。[当日台账](../tasks/20261212-tasks.md#20261212-06)

**位置**：`src/coding_agent/cli/transcript.py` 与 `src/coding_agent/cli/render.py` 的 Rich Markdown 输出。

**影响**：行内代码与浅色正文背景出现色块反差。

<a id="fix-014"></a>
## FIX-014 自动摘要来源超出预算后未生成历史摘要

- 发现日期为 2026-12-13，状态为已修。见[分批真实端点和故障恢复验收](../history/log-20261214-summary-batches.md)。
- 现象与影响见[体素游戏评估第 4.1 节](../reports/20261213-voxelcraft/README.md)。首轮自动摘要在请求发送前超出预算，会话结束时仍无可用摘要。
- 位置为 `src/coding_agent/core/context.py` 的 `summarize` 与 `SummaryContext.__call__`。使用[原会话回放](../reports/20261213-voxelcraft/replay.txt)可复现。

<a id="fix-015"></a>
## FIX-015 截断后的彩色终端输出经转义仍超过输入预算

- 发现日期为 2026-12-13，状态为已修。见[64,000 输入预算回归及真实端点验收](../history/log-20261214-tool-result-budget.md)。
- 现象与影响见[体素游戏评估第 4.2 节](../reports/20261213-voxelcraft/README.md)。Bash 已按字节截断，最新工具组在请求组装时仍超过本地预算，当前执行停止。
- 位置为 `src/coding_agent/core/tools/output_accumulator.py` 与 `src/coding_agent/core/context.py`。见[配对组离线复现](../reports/20261213-voxelcraft/replay.txt)。本例与 FIX-006 的字节估算有关，已有 FIX-004 对应的显式恢复入口。

<a id="fix-016"></a>

## FIX-016 基础配置自动限制单次输出为 4,000

- 2026-12-15 发现，已修。位置为 `src/coding_agent/config.py` 和 `.env.example`。
- 未指定输出上限时，`run` 在第 2 步输出 4,000 token 后以 `model_length` 停止。详见[请求与端点验收](../history/log-20261215-output-limit.md)。

<a id="fix-017"></a>

## FIX-017 交互式 run、resume 和 approval 遇到 Bash 审批直接退出

- 2026-12-15 发现，2026-12-16 本地已修。位置为 `src/coding_agent/cli/main.py` 的 run、resume 和 approval 入口。见 [Issue #24](https://github.com/lsgoblin/Li-Agent/issues/24)。
- 现场会话第 48 步的布局检查命令含 `rm layout-check.js`，命中 ASK。整条命令未执行，保存为 `requires_approval` 后退出，终端未提供即时决定选项。离线分类确认移除清理段后其余部分为 ALLOW。

- 12 月 16 日复现第 30 步审批后，第 34 步遇到新的请求直接退出。见 [Issue #25](https://github.com/lsgoblin/Li-Agent/issues/25) 和[逐条审批测试](../../tests/coding_agent/test_cli_interactive_approval.py)。

<a id="fix-018"></a>

## FIX-018 npm 安装命令简写与全称的审批分类不同

- 2026-12-15 发现，已修。见[合并后复验](../history/log-20261222-mcp-approval.md)。位置为 `src/coding_agent/core/safety.py` 的 ASK_PATTERNS。
- [工厂游戏会话](../reports/20261215-factory/README.md)第 30 步安装测试依赖时未要求批准。首次离线分类下，同一依赖的 npm i 与 npm install 分别为 ALLOW 和 ASK。

<a id="fix-019"></a>

## FIX-019 Live 每片重排全部历史

- 2026-12-16 本地已修。`StreamRenderer.visual_event` 每片同步调用完整排版和刷新。[固定流回放](../history/log-20261216-stream-prefix.md#stream)中 512 片连同结束事件共刷新 513 次。

<a id="fix-020"></a>

## FIX-020 恢复后丢失主请求前缀计量

- 2026-12-16 本地已修。`SummaryContext.restore` 在同前缀恢复时无可用样本。[离线复现](../history/log-20261216-stream-prefix.md#prefix)中缺样本组估算 30,266，连续组 14,263，预算 18,000 下触发结果不同。旧快照缺少样本。

<a id="fix-021"></a>

## FIX-021 参数未拼完时断流缺少阶段证据

- 2026-12-16 本地已修。模型适配器收到工具参数片但未形成完整工具调用时，外层未收到事件，无法区分首片前断流，超时可能触发重试。见[本地断流记录](../history/log-20261216-p1.md)。

<a id="fix-022"></a>

## FIX-022 任务限定项目内写入时 Bash 仍能写到外部

- 2026-12-16 已知限制。本地工厂对照中有工作区外临时脚本及清理记录。[macOS 本地验证](../history/log-20261216-p1.md)覆盖已识别的工作区限定任务。Linux 另见[隔离复验](../history/log-20261222-linux-security.md)。未识别的自然语言、独立子目录范围与其他平台的能力仍有限。

<a id="fix-023"></a>

## FIX-023 macOS 下两项终端按键测试与剪贴板空图测试失败

- 2026-12-18 在 996719a 的独立源码副本及开发工作区复现。`test_transcript.py::test_ctrl_o_toggles_tool_block_before_commit` 报应用未运行，`test_ui_settings.py::test_real_prompt_key_dispatch_default_and_after_override` 的状态断言失败，`test_input_shortcuts.py::test_clipboard_image_reports_no_image` 实际进入仅支持 Windows 的分支。证据见[回归记录](../history/log-20261218-agent-harness.md)。未据此判定真实终端按键行为。
- 已修，见[合并后复验](../history/log-20261222-mcp-approval.md)。macOS 下仍不支持直接粘贴剪贴板图片。

<a id="fix-024"></a>

## FIX-024 切换工作区后沿用原项目配置和一次性授权

- 2026-12-18 已修，见[返修复验](../history/log-20261218-agent-harness.md#返修复验)。初次复现于 `harness/workspace.py:bind_workspace、config.py:for_workspace`。另在原工作区的上级新增 .git 后复现旧授权沿用，见[二次复审](../history/log-20261218-agent-harness.md#二次复审)。在 A 用相对工作区 . 创建配置，切至 B 再绑定 B，仍保留 A 的 7 次重试和扩展许可。直接替换 workspace 字段也复现。见[审核记录](../history/log-20261218-agent-harness.md#审核复测)。

<a id="fix-025"></a>

## FIX-025 借入的项目扩展在持久授权撤销后仍提供工具

- 2026-12-18 已修，见[返修复验](../history/log-20261218-agent-harness.md#返修复验)。初次复现于 `harness/builder.py:AgentBuilder.build、harness/runtime.py:AgentRuntime.turn`。持久信任改为拒绝后，同一项目借入已激活的 WorkspaceExtensions 仍出现 sample，新加载时无该工具。见[审核记录](../history/log-20261218-agent-harness.md#审核复测)。

<a id="fix-026"></a>

## FIX-026 激活回调抛出取消异常时未调用清理回调

- 2026-12-18 已修，见[返修复验](../history/log-20261218-agent-harness.md#返修复验)。初次复现于 `harness/runtime.py:AgentRuntime.turn、core/extensions.py:ExtensionRuntime.activate`。同步激活回调写入标记并抛出 asyncio.CancelledError，调用者收到取消，已登记的清理回调未写入释放标记。见[审核记录](../history/log-20261218-agent-harness.md#审核复测)。

<a id="fix-027"></a>

## FIX-027 跨工作区重建时覆盖 SDK 显式重试设置

- 2026-12-18 已修，见[返修复验](../history/log-20261218-agent-harness.md#返修复验)。初次复现于 `config.py:Config.for_workspace`。对 from_env 返回的配置通过 dataclasses.replace 指定 model_max_retries=0，绑定没有项目设置的另一工作区后得到 2。见[审核记录](../history/log-20261218-agent-harness.md#审核复测)。

<a id="fix-028"></a>

## FIX-028 规划模式工具清单出现受限命令名

- 2026-12-21，Beta 开发中间版本的 `cli/plugin_view.py` 在只读规划的 `/tools` 输出中显示 bash 名称。工具注册仍受限。强制规划、历史分支和欢迎页共 10 项断言失败。[复验证据](../history/log-20261221-beta-vision.md)。状态为已修。

<a id="fix-029"></a>

## FIX-029 截图输出目录与图片工具可读范围不一致

- 2026-12-21，本地会话 8fd691c6 第 27 步。默认权限下 Bash 在 /tmp 生成三张截图，工作区在用户目录，read_image 拒绝读取。builtin/filesystem 与 core/tools/read_image.py 未提示可用的项目内路径。 状态为已修，见[离线复验](../history/log-20261221-beta-vision.md#截图路径与重复失败)。

<a id="fix-030"></a>

## FIX-030 同批不同参数的工具失败触发无进展停止

- 2026-12-21，本地会话 8fd691c6 第 27 步。agent_core/loop.py 对三个不同图片路径的相同拒绝文案产生相同动作签名，模型收到反馈前运行已停止。 状态为已修，见[离线复验](../history/log-20261221-beta-vision.md#截图路径与重复失败)。

<a id="fix-031"></a>

## FIX-031 最终正文为空仍标记成功

- 2026-12-21。工具成功后，模型只返回 stop，主循环仍以 done 结束，用户没有收到最终答复。见 [Agent 主循环](../../src/agent_core/loop.py#L360)。 [复现记录](../tasks/20261221-tasks.md#20261221-10)。状态为已修。
- 空白正文不再写入成功消息。步数允许时仅补答一次，禁用工具并拦截额外调用。补答仍为空或无剩余步数时以 `model_empty_answer` 结束。见[主循环回归](../../tests/agent_core/test_empty_answer.py)和[临时会话回归](../../tests/coding_agent/test_empty_answer_session.py)。

<a id="fix-032"></a>

## FIX-032 普通 Chat 重复显示工具卡片，最终答复滚出可视区

- 2026-12-21。普通 Chat 将完整记录写入终端历史后，又在输入框上方显示相同工具卡片。见 [Chat 收尾](../../src/coding_agent/cli/chat.py#L496)和[历史提交逻辑](../../src/coding_agent/cli/transcript.py#L60)。 [复现记录](../tasks/20261221-tasks.md#20261221-11)。状态为已修。
- 普通模式提交后移除输入区的卡片副本，F7 仍可查看和展开历史工具。见[102×52 双卡片回归](../../tests/coding_agent/test_transcript.py)和[长答复回归](../../tests/coding_agent/test_chat.py)。


<a id="fix-033"></a>

## FIX-033 隔离浏览器合法 302 导航失败

- 2026-12-21，builtin/web/browser.py。Chromium 访问已授权的本地 /go 收到 302 后未请求同源 /article，导航失败。多跳的第二个目标被拒绝后，错误页面曾返回成功状态。见 [test_browser_redirect_and_stop](../../tests/coding_agent/web/test_browser.py)。状态为已修。

<a id="fix-034"></a>

## FIX-034 轮次结束时替代注册表缺少清理方法

- 2026-12-21，harness/runtime.py。普通 ToolRegistry 缺少 aclose，轮次退出抛出 AttributeError，遮盖取消和检查点错误。见 [中断回归](../../tests/coding_agent/test_parallel_tools.py) 的 cancel 和 checkpoint 两例。状态为已修。

<a id="fix-035"></a>

## FIX-035 搜索旧凭据复用和转义回显

- 2026-12-21，builtin/web/search.py。当前模型切换后，搜索凭据与环境内旧模型密钥相同时仍发起模拟 POST。服务端以 JSON 转义回显合成密钥时，结果出现明文。见 [test_search_rejects_other_model_key_and_redacts_decoded_payload](../../tests/coding_agent/web/test_search.py)。状态为已修。

<a id="fix-036"></a>

## FIX-036 搜索引用在链接中间截断

- 2026-12-21，builtin/web/search.py。60 字节预算下第二个编号的来源网址只保留前半段，指向错误路径。见 [test_search_citation_is_never_a_partial_url](../../tests/coding_agent/web/test_search.py)。状态为已修。

<a id="fix-037"></a>

## FIX-037 抓取遗漏重复响应头中的禁止缓存指令

- 2026-12-21，builtin/web/fetch.py。同一响应先后声明 no-store 和 max-age，第二次读取命中缓存。涉及 plugin_runtime/network.py。见 [test_no_store_is_preserved_across_repeated_headers](../../tests/coding_agent/web/test_fetch.py)。状态为已修。

<a id="fix-038"></a>

## FIX-038 调用预算用尽后不能主动关闭浏览器

- 2026-12-21，builtin/web/browser.py。max_calls 为 1 时，启动后 stop 返回预算错误，浏览器需等到退出轮次才关闭。涉及 builtin/web/__init__.py。见 [test_stop_after_call_budget](../../tests/coding_agent/web/test_browser.py)。状态为已修。

<a id="fix-039"></a>

## FIX-039 无效 Attach 丢失当前浏览器上下文

- 2026-12-21，builtin/web/browser.py。配置越界端口和非法 UUID 时，Attach 失败后标签页不可访问。见 [test_invalid_attach_does_not_discard_active_context](../../tests/coding_agent/web/test_browser.py)。状态为已修。

<a id="fix-040"></a>

## FIX-040 拒绝表单导航后下一次打开合法页面失败

- 2026-12-21，builtin/web/browser.py。POST 被拦截后，Chromium 内部错误页打断随后的合法导航。POST 目标未收到请求。见 [test_navigation_invalidates_refs_and_unapproved_forms](../../tests/coding_agent/web/test_browser.py)。状态为已修。

<a id="fix-041"></a>

## FIX-041 隐藏容器中的嵌套样式使正文提取异常

- 2026-12-21，builtin/web/fetch.py。父节点设为 display:none、子节点也有 style 时，读取已移除的后代抛出 AttributeError，页面其余正文不可用。见 [test_nested_hidden_content](../../tests/coding_agent/web/test_fetch.py)。状态为已修。

<a id="fix-042"></a>

## FIX-042 HEAD 请求按实体长度误报超限

- 2026-12-21，plugin_runtime/network.py。HEAD 的正文为空，但对应 GET 的实体长度超过单次预算时被拒绝。见 [test_head_counts_only_received_body](../../tests/coding_agent/web/test_fetch.py)。已修。

<a id="fix-043"></a>

## FIX-043 浏览器导航超时仍有在途请求

- 2026-12-21，builtin/web/browser.py。打开慢页面触发 Playwright 导航超时后，仍有未结束的路由任务和活动上下文。见 [test_navigation_timeout_releases_routes](../../tests/coding_agent/web/test_browser.py)。已修。

<a id="fix-044"></a>

## FIX-044 Bash 中断夹具找不到 python，未等到启动标记

- 2026-12-21 首见 `tests/coding_agent/test_chat.py` 的真实模型中断测试返回 done。在未激活虚拟环境的 macOS 隔离复现时，Bash 报 `python: command not found`，进程启动标记不存在。`test_approval.py` 的已批准进程取消测试同条件下等待超时。已修，见[合并后复验](../history/log-20261222-mcp-approval.md)。

<a id="fix-045"></a>

## FIX-045 Bash 与搜索子进程继承宿主凭据变量

- 2026-12-22 在 7d8d66a 的隔离副本复现。core/tools/bash_options.py 向 hook 和 Bash 传递含合成凭据的环境，core/tools/discovery.py 启动 rg 未指定独立环境。未使用真实凭据，未观察或推断对外泄露。安全开发分支已修，见[测试与边界](../history/log-20261222-tool-environment.md)。

<a id="fix-046"></a>

## FIX-046 单端点配置更改地址后可以直接追加旧会话

- 2026-12-22，coding_agent/app.py 的会话创建与恢复。旧 test_diagnostics 用例直接变更回环地址后继续发送历史，无独立确认。新建会话场景已修，见[回环 HTTP 及附件计数](../history/log-20261222-linux-security.md#continuation)。旧单端点日志缺少原始端点标识。

<a id="fix-047"></a>

## FIX-047 扩展入口变化后旧的已绑定调用仍然有效

- 2026-12-22，core/extensions.py 与 cli/chat.py。test_chat_defers_hot_reload_during_a_running_turn 原先在入口被替换后仍观察到旧命令输出。已修，见[旧命令、预备回调和恢复用例](../history/log-20261222-linux-security.md#continuation)。未覆盖间接依赖变化。

<a id="fix-048"></a>

## FIX-048 运行时摘要提示变化导致冻结输入与原用量不匹配

- 2026-12-22，evals/token_baseline.py。历史计量样本的 summary 输入受运行时提示变动影响。Linux 复现四项摘要指纹不匹配，见[续验](../history/log-20261222-linux-security.md#deep-isolation)。已修，原始实测数据未变。

<a id="fix-049"></a>

## FIX-049 连接中断后额外发出未计入预算的 GET

- 2026-12-22，plugin_runtime/network.py。Linux 三容器联测 tri1 中，web_fetch 设置 retries=0 后，受控服务在响应前断连，同一路径仍收到两次 GET。已修，见[服务端计数及断连预算回归](../history/log-20261222-linux-security.md#multi-container)。

<a id="fix-050"></a>

## FIX-050 递归搜索返回应用停用标记内容

- 2026-12-22，core/tools/discovery.py，Linux 合并版 5872fd5。[边界测试](../../tests/coding_agent/test_release_boundaries.py) 的 test_sensitive_files_in_search_and_file_tools 中直接路径拒绝，递归搜索返回 STOP-42 的合成标记。仅使用合成数据。已修，见[复验记录](../history/log-20261222-security-acceptance.md)。

<a id="fix-051"></a>

## FIX-051 搜索返回多硬链接文件正文

- 2026-12-22，core/tools/discovery.py，Linux 合并版 5872fd5。[边界测试](../../tests/coding_agent/test_release_boundaries.py) 的 test_search_excludes_linked_files 中搜索返回工作区外合成文件经工作区内硬链接暴露的正文。仅使用合成数据。已修，见[复验记录](../history/log-20261222-security-acceptance.md)。

<a id="fix-052"></a>

## FIX-052 临时路径较长时审批面板的整行断言失败

- 2026-12-22，tests/coding_agent/test_approval.py。Linux 和 macOS 的 80 列终端夹具中，含长临时目录的工作路径折行，七项整行断言失败。已修，见[平台复验](../history/log-20261222-security-acceptance.md)。

<a id="fix-053"></a>

## FIX-053 macOS 临时路径影响凭据与 RPC 测试断言

- 2026-12-23，tests/coding_agent/test_credentials.py 两处脱敏标记在 80 列输出中折行，test_rpc.py 一处断言匹配到正常工作区路径中的 /private。首轮 3 项失败，已修，见 [CLI 回归](../history/log-20261223-cli-release.md)。

<a id="fix-054"></a>

## FIX-054 初始化和用户默认模型接受空 ID

- 2026-12-23，`cli/setup.py`，向导输入全空格、`config model` 传空字符串均返回 0 并写入空模型。已修，见[空值回归](../../tests/coding_agent/test_cli_release.py)和[审核记录](../history/log-20261223-cli-release.md#cli-review)。
