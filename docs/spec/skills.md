# Skills 契约

本文定义技能文件的格式、发现、信任、配置与读取边界。用户命令与配置示例见 [产品说明书](../product/manual.md)，诊断事件字段见 [运行事件协议](runtime-events.md)。

## 文件格式

技能文件为 UTF-8 `SKILL.md`，frontmatter 至少包含 `name` 与 `description`：

```markdown
---
name: receipt
description: 票据归档：生成带归档编号的回执时使用。
---
先读取 references/format.txt，再按用户要求生成回执。
```

`disable-model-invocation: true` 隐藏初始目录条目，仍可显式调用，不是保密或权限隔离开关。启动时仅名称、描述、位置进入模型上下文；匹配任务后模型先用 read 读取正文，再按需读取引用。

## 发现与顺序

宿主先核对 `builtin.skills` 的启用状态。停用后跳过全部技能扫描，包含显式指定的路径。新轮次不继承旧目录的命令、模型提示或附加读取授权。已保存的消息仍按原文回放。提示模板由 `builtin.templates` 独立控制。见[资源隔离测试](../../tests/coding_agent/builtin/test_resources.py)。

默认发现用户 `~/.coding-agent/skills`、`~/.agents/skills` 及可信项目 `.coding-agent/skills`、`.agents/skills`。用户与可信项目的静态资源包 `skills/` 目录也参与发现，见[扩展包契约](packages.md)。项目 `.agents` 从工作目录向上查到 Git 根，无 Git 时止于工作目录。私有技能根接受直接 `.md`；兼容 `.agents/skills` 根只发现含 `SKILL.md` 的目录。技能根命中后不再将内部 references/scripts 当成独立技能。没有默认导入 Codex/Claude 目录。

同名首个保留；发现顺序为 CLI/环境额外路径 → 项目配置路径 → 项目自动来源 → 项目包 → 用户配置路径 → 用户自动来源 → 用户包。重复真实文件去重，冲突/无效文件/失效路径有诊断。

## 项目信任

项目技能默认不加载。以下入口只授权资源加载，不批准 Bash 命令：

- `--trust-project-skills`：仅本次允许项目技能，run/resume/chat 均支持；
- `trust-skills --workspace <path> --allow|--deny`：持久化到用户 `~/.coding-agent/settings.json`；
- `--no-trust-project-skills`：仅本次拒绝，可覆盖持久化允许；
- `--skill <path>`：显式额外根，可重复；`--no-skills` 仍保留这些额外根。

项目范围内的显式路径也要求项目信任。信任绑定真实项目根，不能由项目自己的配置授予。项目静态资源包与项目 Skills 使用同一信任判定；未信任时其 `skills/` 不加载。

[项目资源信任](context.md#项目资源信任)也可用于 Skills。优先采用 `--no-trust-project` 的拒绝，其次采用单次 Skills 参数，再采用项目资源的单次允许或用户文件中的项目资源决定。以上均未指定时才采用 `trust-skills` 的旧记录。旧记录只授权 Skills。

## 配置子集

只使用以下 JSON 子集；文件为用户 `~/.coding-agent/settings.json` 和可信工作目录 `.coding-agent/settings.json`：

```json
{
  "skills": ["../shared-skills/receipt"],
  "noSkills": false,
  "enableSkillCommands": true
}
```

相对路径相对于该 settings.json 所在目录。布尔配置优先级为命令行 > 环境 > 可信项目 > 用户 > 默认；路径数组按项目覆盖用户，环境 `AGENT_SKILL_PATHS`（JSON 字符串数组）和重复 `--skill` 追加路径。环境开关为 `AGENT_NO_SKILLS`、`AGENT_ENABLE_SKILL_COMMANDS`，只接受 true/false。`trustedProjects` 仅在用户文件中有效，由 `trust-skills` 写入绝对项目根到布尔值的映射。

## 显式调用

显式调用完整读取正文并去除 frontmatter，在一条用户消息中保存原始命令、实际正文、来源、位置、路径基准和指纹。恢复直接使用已保存消息，磁盘新正文不会替换旧历史；自动读取的正文沿工具结果保存。首次任务及追问展开超预算均在保存新消息前拒绝。未知名称、读取失败、展开超预算在请求模型前报错；chat 保留可取回的输入，排队命令到安全边界才验证展开。

## 历史与导出视图

普通显示与编辑视图（`/history`、`/history --all`、`/fork --message`、HTML 导出的标题与用户消息）显示原始 `/skill:` 输入及技能元信息（名称、来源、sha256 前 12 位），不展开整段正文；JSONL 导出保留完整冻结消息用于追溯。旧会话没有展开消息时按普通文本处理，不需要迁移。

队列中的 `/skill:` 原文保留到安全边界才展开；展开失败在新增消息前拒绝，不产生半条历史，也不重复提交用户消息。

## 终端查看与补全

chat 中 `/skills` 输出技能数量、可见/隐藏、显式调用开关，以及每个技能的名称、描述、来源、路径与诊断；`/skills refresh` 重新扫描磁盘。输出按终端显示宽度截断，40 与 80 列下关键信息仍可读。查看与刷新只读磁盘，不请求模型、不执行技能、不创建会话。

`/skill:` 前缀补全当前快照中的名称，隐藏技能同样出现并标注；`enableSkillCommands=false` 时不公布名称。列表与补全使用本进程快照，技能变更在下一轮或 refresh 后生效；磁盘错误在补全中跳过，在 `/skills` 中如实报错。

## 刷新与生效点

扫描时点固定为：run 启动、chat 每条新消息保存前、resume 启动、`/skills refresh`。工具批次执行期间不更换技能表：catalog 在创建该轮工具与系统提示时确定，整轮复用。

`/skills` 显示快照指纹（名称、来源与正文哈希的稳定摘要）；`/skills refresh` 重扫并报告与上次快照相比的新增、移除与正文变化。技能新增/修改/删除、配置与信任变化在下一轮或 refresh 后生效；磁盘错误在 `/skills` 中报错，轮次在保存新消息前失败，不产生半条历史。`--no-skills`、`--skill`、`--skill-commands`、`--trust-project-skills` 在 run、resume、chat 三个入口使用同一解析规则。

## 读取边界

- 外部 read 仅允许已登记技能目录内文本；直接 `.md` 文件只授权文件自身。
- 读取重核对真实路径和目录身份，越界、失效或链接替换拒绝。
- 附属文本超过 1 MiB 须拆分；技能文件超过 256 KiB、frontmatter 超过 32 KiB 拒绝。
- read 默认 400 行，有剩余提示时用 offset 继续。

技能发现/读取不执行正文或安装命令，`allowed-tools` 不增加权限。edit/write 仍限工作区；Bash 仍受原 ASK/DENY 约束，其初始目录不是文件系统沙箱。

## 诊断

每次运行首次 `turn_start.data` 附带 `skill_diagnostics` 元组，包含类型、来源路径、原因及同名胜者路径；流式与 no-stream 都显示，不向模型 API 发送内部字段。

## 已知限制

技能列表、补全、刷新快照/指纹与历史/导出视图已交付；真实模型链路已按独立工作区联验（自动选择、显式与隐藏技能调用、附属引用、非零结果回灌、完成态恢复不重跑），真实终端（ConPTY/原生窗口、TTY 交互）与 chat 内审批交互、POSIX/WSL 尚未覆盖；重定向与 `NO_COLOR` 只在离线命令上验证。启动/新提交/恢复会发现当前目录，单次运行不在工具批次中途更换授权表。
