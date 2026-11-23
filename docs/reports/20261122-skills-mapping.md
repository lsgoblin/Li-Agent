# Skills 12 点对齐映射（17-03）

- 日期/时区：2026-11-22 / Asia/Shanghai。
- 范围：会话提出的 12 个功能点与实现位置、日任务、证据的对应，以及与参照 Pi（`D:\test\Pi-Agent`，只读）在发现规则、校验宽容度、隐藏/显式调用、冲突与调用回退上的逐项核对。
- 说明：12 点是会话覆盖编号，不是 12 个产品功能计数；产品状态只在 [功能清单](../product/features.md) 维护。

## 1. 12 点映射

| 点 | 能力 | 实现位置 | 日任务 | 局部证据 | 真实证据 | 结果 |
| --- | --- | --- | --- | --- | --- | --- |
| 01 | 数据/解析 | `core/skills.py`（`split_skill`、`parse_skill`） | 15-01 | `test_skills.py` | — | 通过 |
| 02 | 发现 | `core/skills.py`（`discover_skills`）、`core/ignore.py` | 15-03、16-01 | `test_skill_discovery.py`、`test_skill_ignore.py`、`test_skill_links.py` | 17-02 场景 1 | 通过 |
| 03 | 校验 | `parse_skill`（类型/长度/缺失） | 15-01/03、16-01 | `test_skills.py`、`test_skill_ignore.py`、`test_skill_limits.py` | — | 通过 |
| 04 | 去重/冲突 | `discover_skills` 的 `seen_files`/同名保留与 `_collision` | 15-03、16-01 | `test_skill_discovery.py`、`test_skill_ignore.py` | — | 通过 |
| 05 | 配置/开关 | `core/skill_settings.py`、`cli/main.py`（`_skill_options`） | 15-02、16-03 | `test_skill_settings.py`、`test_skill_cli.py`、`test_skill_refresh.py` | 17-02 场景 7 | 通过 |
| 06 | 初始目录 | `resolve_skill_settings` 的 roots | 15-05 | `test_skill_settings.py`、`test_skill_invocation.py` | — | 通过 |
| 07 | 按需正文/资源读取 | `core/tools/read.py`、`SkillGrant.resolve` | 15-04/05 | `test_skill_read.py`、`test_skill_invocation.py` | 17-02 场景 1、4 | 通过 |
| 08 | 显式调用 | `expand_skill_input`、`app._skill_input`、`cli/chat.py` | 15-06 | `test_skill_invocation.py`、`test_chat.py` | 17-02 场景 2、3 | 通过 |
| 09 | 列表/补全 | `cli/skill_view.py`、`CommandCompleter` | 16-02 | `test_skill_cli_list.py` | 17-02 场景 11（40/80 列渲染；补全仍需 chat） | 通过（本地） |
| 10 | 信任/权限 | `resolve_skill_settings`、`remember_project_trust`、`trust-skills`、`core/approval.py` | 15-02/04、17-01/02 | `test_skill_settings.py`、`test_skill_read.py`、`test_approval.py` | 17-02 场景 7、8、9、10、12 | 通过 |
| 11 | 刷新/历史恢复 | `SkillCatalog.fingerprint`、`catalog_diff`、`core/skill_message.py`、`core/session.py`、`core/export.py` | 16-03/04 | `test_skill_refresh.py`、`test_skill_history.py` | 17-02 场景 6 | 通过 |
| 12 | 回归/真实验收/文档 | `tests/coding_agent/test_skill_*.py`、本目录报告、`spec/skills.md` | 15-06、17-01～03 | 17-01 分组回归 | 17-02 联验（含多轮与恢复） | 进行中（本条交付） |

## 2. 与 Pi 的逐项核对

| 维度 | Pi（`packages/coding-agent/src/core/skills.ts`、`agent-session.ts`） | 本项目 | 判定 |
| --- | --- | --- | --- |
| 发现规则 | 目录含 `SKILL.md` 即技能根、不再向内递归；根目录直接 `.md` 也加载；子目录递归；跳过 `.` 开头与 `node_modules`；忽略文件用 `ignore` npm 包；来源含用户 `~/.agents/skills` 与项目 `.agents/skills`（`package-manager.ts`） | 同构；忽略规则用自研 matcher（`!` 反向、目录尾斜杠、锚定/非锚定、`*`/`?`/`**`、字符类），不新增依赖 | 一致，忽略语义为常用子集 |
| 来源顺序 | `loadSkills` 先用户后项目，再追加显式路径；同名首个保留 | CLI/环境 → 项目配置 → 项目自动 → 用户配置 → 用户自动；同名首个保留（15-02 冻结） | **差异**：同名时项目胜；按应用调用链固定，不在本轮改 |
| 校验宽容度 | name 不合规只 warning 仍加载；description 缺失不加载；description 超 1024 字符 warning 仍加载；frontmatter 解析失败 warning 不加载 | 同；另把 frontmatter 类型错误判为读取/解析失败，frontmatter 超 32 KiB 拒绝 | 一致，更严格 |
| 隐藏/显式 | `disable-model-invocation` 不进初始目录，显式 `/skill:name` 仍可用 | 同；命令开关关闭时显式入口也不公布名称 | 一致 |
| 冲突 | 只报 collision 诊断（胜者/败者路径），保留首个 | 同，并附 `source`/`winner_source` | 一致，信息更全 |
| 调用回退 | 未知技能或读取失败时**原样透传**，把 `/skill:x` 当普通文本发给模型 | 未知/读取失败/超预算**在请求前拒绝**；chat 保留草稿，排队命令到安全边界才展开 | **差异（有意）**：避免把命令误当正文发送、避免半条历史；代价是不复刻 Pi 的宽松透传 |
| 历史存储 | 展开后的正文直接作为用户消息保存，无原始命令与指纹 | 保存原始输入、正文、来源、位置与指纹；显示用原文，JSONL 保留完整冻结消息 | **差异（有意）**：可追溯、恢复不依赖磁盘新正文；旧会话按普通文本兼容 |
| 列表/补全/刷新 | 交互模式注册 `/skill:name` 命令；无列表命令、无指纹、无刷新差异 | `/skills`、`/skills refresh`、快照指纹、刷新 diff | 本地扩展，超出 Pi |
| 读取边界 | 跟随符号链接，未做授权根越界检查 | 授权根 + 真实路径 + 目录身份校验，越界/替换拒绝 | 一致且更严格 |
| 规模上限 | 无显式上限 | 技能文件 256 KiB、frontmatter 32 KiB、累计读取 16 MiB、条目 10000、深度 32、技能数 512 | 本地加固 |

结论：与 Pi 的差异集中在“来源顺序”“调用回退”“历史存储”三处，均为有意选择并已在上表说明；其余行为一致，权限与规模边界更严格。未把未实现机制当作设计取舍销项。

## 3. 文档与状态同步

- [Skills 契约](../spec/skills.md)：发现顺序、信任、显式调用、历史视图、刷新时点、读取边界与已知限制均为当前事实，本轮按 17-02 结果更新已知限制。
- [产品说明书](../product/manual.md)：`/skills`、`/skills refresh`、`/skill:` 补全、显式调用参数、信任开关、外部只读与导出视图说明与实现一致。
- [功能清单](../product/features.md)：EXT-01 状态为“可用”，已列明交付能力与未覆盖项。
- 导航：[文档索引](../README.md) 已加入本轮三份报告。
- 台账：11-15/11-16 已完成，11-17 三项按进度登记。

一致性检查（2026-11-22）：15 个 CLI 命令（run、resume、chat、trust-skills、sessions、name、tree、show、diagnose、approval、fork、history、compact、export、import）与 26 个 chat 命令在说明书中都有对应条目；抽查配置键（`skills`、`noSkills`、`enableSkillCommands`、`trustedProjects`）与默认发现目录，与 [Skills 契约](../spec/skills.md) 一致。发现一处不一致：说明书称审批取消返回未完成退出码 1、fork 摘要失败返回 1，实际均为 2，原因是已登记的 `typer.Exit` 捕获缺陷；文档写的是预期契约，本轮未改代码也未改文档口径，缺陷修复后即一致。

## 4. 未覆盖与差异登记

- 真实终端（ConPTY/原生窗口、TTY 复跑 40/80 列、`/skills` 与补全的真实按键、页键）、chat 多轮（非交互终端下按设计拒绝）：本机无交互终端且审批提示被禁用，未验，不视为通过。重定向与 `NO_COLOR` 已在离线命令上验证无 ANSI 转义。
- POSIX/WSL 与大小写不敏感文件系统未跑。
- 真实 ACL 收回仍为故障注入。
- 与 Pi 的三处有意差异（来源顺序、调用回退、历史存储）按上表保留，未在功能清单中折算为完成率。
