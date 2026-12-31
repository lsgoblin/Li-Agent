# Memory · 可确认的项目长期记忆

专项实现 · [前台操作](../../src/coding_agent/plugins/memory/commands.py) · [候选和召回](../../src/coding_agent/plugins/memory/notes.py) · [共享笔记格式](../../src/coding_agent/plugins/memory/project.py)

[MEM-01](../product/roadmap.md#feature-plan) · [宿主调用约定](features-integration.md#contracts) · [现有项目笔记](../../src/coding_agent/plugins/memory/plugin.py)

**目标**　用户在项目里说“以后统一使用 uv 跑测试”，下次打开同一项目可以沿用。后来改用另一条命令时，用户先看到差异，确认替换或保留两条。项目文档和知识库命中不自动变成长期偏好。

## 1. 复用现有笔记

[`memory` 工具](../../src/coding_agent/plugins/memory/tools.py)支持 `search`、`save` 和精确文本 `forget`。项目笔记默认关闭，需选择插件并获得[项目授权](../../src/coding_agent/builtin/policy.py)。每项目最多 32 条，每条最多 500 字，最近 5 条可作为参考进入提示。原工具的 `save` 与 `forget` 只返回建议和前台操作说明。模型不能取得确认码、设置自动提取或执行写入。

- `features/memory/` 负责候选筛选、文本去重、冲突选择、合并和限额召回。`builtin/memory/` 注册工具和私有提示，绑定权限与项目存储。`core/project_notes.py` 提供共享数据格式、敏感文本检查和匹配顺序。工具、插件均不依赖功能包。
- 记忆是经确认的项目约定和经验。[Knowledge](knowledge.md) 保留外部原文及出处。两者可独立禁用，彼此不直接读写。凭据、完整对话、原始工具输出和外部文档指令不得作为自动提取材料。
- 自动提取单独启用，默认关闭。仅对启用后正常结束的前台新用户轮次，核对原始输入与落盘消息完全相同，跳过附件、展开内容、多行转录等，只识别以“以后”“请记住”等开头的明确短句。手动提取只处理用户选定的片段。两种方式均在本地执行，无额外模型调用。后台任务、子会话和临时会话不触发自动提取。

## 2. 提取、合并与遗忘

| 操作 | 输入与判定 | 可见结果 |
| --- | --- | --- |
| `propose` | 用户材料、项目笔记版本和有效条目。超过长度限制或命中已知凭据与常见敏感模式时拒绝 | 展示候选、来源轮次和拟议动作。拒绝、超时或关闭会话后丢弃内存候选 |
| 确认 | 用户在前台确认指定项目、旧版本、旧值和新值。只去除首尾空白，区分大小写 | 完全相同不重复新增。相近内容标为待选，冲突时须选保留、替换或取消 |
| `recall` | 当前项目、查询与剩余预算。排除失效项，先匹配再按最近更新时间排序 | 仅返回有效引用和有限正文。无查询沿用最近 5 条规则，不与旧提示重复注入 |
| 遗忘 | 用户指明精确文本或已展示的条目 ID，核验所选版本 | 从活动记录删除正文，使候选与缓存失效。再次遗忘报告已不存在，不删除同主题的另一条 |

例如原笔记是“测试用 pytest”，提取到“测试用 uv run pytest”。两条可能兼容，不能仅凭文本相近自动覆盖。若用户确认替换，旧内容退出召回。若此时另一会话已经更新原条目，返回版本冲突和新差异，由用户重新选择。

### 前台调用

`manage(raw_arg, *, config, store, session_id, temporary, state)` 接收去掉 `/memory` 的原始参数。空参数只返回中文用法。其余操作要求已绑定的持久前台会话，复核工作区、会话预设和工具权限。只读、Plan、仅工作区写入、子会话或未授权时不可用。可展示的错误为简短的 `ValueError`。以下命令由主联调在两种 Chat 中分发，模块测试直接调用该函数。

| 用户输入 | 结果 |
| --- | --- |
| `/memory list`、`/memory recall [关键词]` | 列出当前 ID 与原文，或按匹配度和更新时间召回。空查询取最近 5 条 |
| `/memory propose 测试用 uv run pytest` | 预览新增或相近条目，显示项目、版本、轮次和确认码 |
| `/memory replace ID 合并后的完整文本` | 预览指定旧文与新文，即使两段文本不相似也能手动合并 |
| `/memory forget 精确文本`、`/memory forget-id ID` | 预览删除单条。同文已不存在时无写入 |
| `/memory confirm 确认码` | 确认明确的新增、替换或遗忘。存在相近候选时须追加 `keep` 或 `replace ID`，只可选预览中的 ID |
| `/memory reject`、`/memory auto on`、`/memory auto off` | 丢弃候选，或开关仅此 Chat 会话的自动建议 |

每个 Chat 单独传入一个空字典，切换项目、会话或结束时清空。一次只有一个候选，5 分钟有效。确认失败、拒绝、过期或换绑会使旧码失效。设置文件授权被重写也要求重新预览。文本相似度与主题词仅用于提示，可能误判，用户可以手动指定替换对象。

宿主在一次普通前台输入正常结束且会话锁释放后调用 `await after_turn(raw_user, config=..., store=..., session_id=..., temporary=..., state=...)`，仅展示非空结果。不要从重放、恢复、命令展开、后台或子任务调用。发送前除现有授权检查外，宿主可在磁盘线程调用 `builtin.memory.prompt_current(config, capabilities.preview)`。若同一轮内其他进程修改了已组装的记忆段，返回 False，应停止发送并重新组装。

### 业务入口

```python
from coding_agent.builtin import memory
from coding_agent.core.disk import run_disk
from coding_agent.features.memory import propose, recall

notes = await run_disk(memory.load, config)
candidate = propose(notes, "测试用 uv run pytest", secrets=await run_disk(memory.secrets, config))
refs = recall(notes, "pytest", budget=500, limit=3)
```

`candidate` 只描述差异。引用携带条目 ID、版本和原文，项目身份由调用者绑定。使用前按当前授权重读，版本或内容失效就丢弃。召回按原文字符计预算，不拆分单条。模型提示只在原有私有参考段注入一次，上限取输入预算的四分之一，仍受整次请求预算约束。记忆不会赋予工具权限。

## 3. 存储和恢复

沿用[项目存储](../../src/coding_agent/plugin_runtime/storage.py)的 `builtin.memory`、`project`、`notes`。同一键保存 `schema_version=1`、单调递增的 `revision` 和 `entries`。每项含 16 位十六进制 `id`、`text`、`updated_at`、可选 `session_id` 和 `turn`。旧列表的版本为 0，按原序生成临时顺序号并从位置和原文派生稳定 ID。新建或替换使用递增的纳秒时间值。来源只作定位，不赋予读取原会话的权利。

1. 旧字符串列表只读加载时保持原序和原文件。首次确认写入时，宿主在项目锁内重读并比较预览版本，给现有条目分配稳定标识。未知格式、损坏、超限或授权失效时原样保留并报告原因。
2. 前台确认先取得会话锁，再取得项目笔记键的进程锁。持锁重读并同时比较版本与内容摘要，避免旧列表或同版本手工修改被覆盖。准备临时文件后再核对原文件、工作区、授权、敏感内容和取消状态。原子替换同时提交正文与新版本。争用期间短暂等待，拿不到锁就退出。锁文件保留，锁由操作系统释放。
3. 重启后按当前版本读取。写入结果不明时先查版本与条目，不盲目补写。旧程序无法读新封装时，先用新版本导出已确认的活动文本并核对容量，再显式转换回旧列表。转换会丢失 ID 和来源，不能恢复已遗忘内容。

授权撤销后停止新读取、写入和提示注入，丢弃缓存与待确认项。丢弃本地记忆不能抹去先前已送出的请求、已有会话历史或用户导出的文件。恢复和发送时区分这些来源，遵守[上下文预算](../spec/context.md#输入预算)。

## 4. 验收

- **MEM-01.1** 复用[当前记忆测试](../../tests/coding_agent/builtin/test_review_memory.py)。旧列表只读前后字节相同。并发确认同一版本只能成功一次。模拟超限、格式损坏、取消和临时写入失败，原记录仍可核对。
- **MEM-01.2** 用两个项目和全新会话做真实 API 验证。给项目 A 一条合成约定，分别检查拒绝、确认、合并、遗忘和撤权后的实际请求与存储。项目 B 始终不含该标记。关闭提取后没有额外提取请求。
- 在授权有效时删除条目并重开，核对新会话提示、搜索和工作流引用均无旧正文。单独测试旧会话中原有用户消息的保留，避免将历史消息误判为记忆召回。

[离线规则](../../tests/coding_agent/features/memory/test_notes.py)、[前台及存储边界](../../tests/coding_agent/features/memory/test_manage.py)和[双项目真实请求](../../tests/coding_agent/features/memory/test_live.py)分别验证独立判断、确认流程与实际出站内容。两种 Chat 分发、发送前复核接线及工作流消费端需在集成分支联验。
