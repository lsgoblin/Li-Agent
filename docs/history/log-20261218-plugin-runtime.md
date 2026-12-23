# 插件运行时两阶段交接

2026-12-18，macOS，Python 3.12，`codex/plugin-harness`，基线 `8d2d571`。首日插件改动已通过最终独立审核，本地提交 `9659743`，未推送。首日 94 个 HAR、6 个 BPL 的逐项清单及阶段测试见[当天任务](../tasks/20261218-tasks.md)。06 的独立记录见[默认 Agent 构建](log-20261218-agent-harness.md)。

## 如何使用

对 SDK 传入的 `Config`，以 `preset_plugins` 与 `enabled_plugins` 的交集扣除 `disabled_plugins`。前两者为 None 时各自不设限制。工具允许列表 `allowed_tools=()` 禁用所有工具，`read_only=True` 只允许已有的宿主只读工具。搜索仍受 `discovery_tools` 控制。禁用命令执行可传 `disabled_plugins=("builtin.shell",)`。程序预览可在 `AgentBuilder.build(config)` 返回的运行时中进入 `async with runtime.turn([]) as caps`，检查 `caps.preview.text`、`caps.preview.sections`、`caps.preview.measurement`、`caps.tool_info` 和 `caps.registry.schemas()`。正常轮次会激活已授权插件。仅检查用 `activate=False`，仍会导入并注册已授权代码。

受信项目的示例可放在 `.coding-agent/plugins/demo.json` 与同级 `demo.py`，或放在子目录内命名为 `plugin.json`、`plugin.py`。静态清单只声明元数据，不接受自报来源或信任。

```json
{"id":"demo","version":"1.0","api_version":1,"capabilities":["prompts"],"config_keys":["style"]}
```

```python
def register(ctx):
    ctx.prompts.register("style", ctx.config.get("style", "Keep responses concise."), order=80)
```

宿主须先检查代码并明确授予项目执行信任，再为该工作区配置 `plugin_grants={"project:demo": ("prompts",)}`。用户目录来源用 `user:demo`。仅按 ID 注入声明过的 `plugin_config` 键。首日仅提供宿主配置字段，未实现次日的多层配置和 CLI 预设。旧项目入口与 wheel 保留原授权和启用条件，资源信任不能授权 Python。进程内任意 Python 不是沙箱，清理和回滚只覆盖宿主管理的贡献，不能撤销任意外部操作。

## 自审与返修

- [静态协议和发现](../../src/coding_agent/plugin_runtime/)在调用前拒绝不支持的 API、非法或重复 ID、伪造来源和越界入口。注册入口同步返回 None。候选执行与公开发布分离。
- [生命周期](../../src/coding_agent/core/extensions.py)按实际激活顺序逆序清理。独立验收发现同批后一个插件撤权后前一个仍可发布。[四个回归场景](../../tests/coding_agent/plugin_runtime/test_registration.py)分别覆盖聊天、普通加载和整项目、单插件撤权，修复前全部失败。最终发布前重新检查项目根、授权和包索引，清理引起授权变化时继续复核。仅从保留实例发布工具。复验命令、工具、事件、提示、变换、安全回调无残留，合法实例保留，退出不重复清理。相关集合 188 通过、2 未选。
- [权限和审批](../../tests/coding_agent/plugin_runtime/test_permissions.py)复查单实例借入、失效令牌、拒绝、取消、审计脱敏与审批通知后撤权。工具参数不传给首日安全回调。拒绝或异常时禁止执行，宿主仍校验原审批绑定。独立回归 197 通过、2 未选。
- [内置工具与资源](../../tests/coding_agent/builtin/)验证默认顺序、空允许列表、禁用 Shell、同名冲突、读取授权和模板优先级。[提示预览](../../tests/coding_agent/prompts/test_sections.py)核对真实请求、规则原文、动态段条件、来源、计量文本及摘要只注册路径。输入预检复用正常执行快照。
- 首轮全量收集发现两个同名测试模块，给新增测试包加包标识后恢复。随后出现 RPC 并发取消时 run_end 未标记持久化，和 FIX-023 分开处理。[确定性回归](../../tests/agent_core/test_events.py)先复现请求前检查点取消导致最终状态丢失。仅在请求前的稳定边界允许保存取消状态，工具执行后的检查点失败仍保持不确定状态。事件与并行测试 14 通过，RPC 双客户端取消测试连续 10 次通过。

## 最终验证

从无 .env 的临时目录调用仓库 .venv 的 Python，将 .venv/bin 加入 PATH，PYTHONPATH 包含仓库和 src，TMPDIR=/tmp，测试目录传绝对路径。各阶段测试集合重叠，不累加。

- 同 06 的 `pytest -q tests/agent_core tests/coding_agent -k 'not live'`，1194 通过、18 跳过、62 未选、3 失败。仅 [FIX-023](../fix/README.md#fix-023) 的剪贴板空图及两个终端按键节点。审批超时、模板、RPC、恢复、压缩、分支、委派、重载本次均通过。
- `pytest -q tests/ai tests/evals -k 'not live'`，58 通过、8 未选。
- 使用项目配置和临时测试目录复跑 06 的三项真实 API 验证，恢复且不重复编辑、手动压缩后继续、分支摘要保留被放弃分支信息全部通过，耗时 77.58 秒。

## 09 重开复核

在 `codex/plugin-harness` 的现有工作区用合成数据重跑，[注册与生命周期测试](../../tests/coding_agent/plugin_runtime/test_registration.py)新增 15 例。首批补齐失败回退场景后 6 失败、21 通过，修复后 27 通过。自审扩展类型与数值日志检查后再现 2 失败、27 通过，最终 `pytest -q -W error` 29 通过。

1. **借入授权**　修前和修后均通过。保持项目信任，仅删除 `project:demo` 的授权，整组和单实例借给 AgentBuilder 均无法获得旧工具、命令或提示。另测禁用和撤销项目信任，两种借入方式共 6 例。拒绝借入不会替原宿主清理。原宿主撤销授权或退出后，已保存的工具执行绑定也拒绝调用。
2. **有效配置**　修前替换配置对象、原地修改都可能复用旧命令，嵌套变更仍可借入，候选失败可回退到过期配置。现在 [loader.py](../../src/coding_agent/plugin_runtime/loader.py) 与 [extensions.py](../../src/coding_agent/core/extensions.py) 在重载、借入、失败回退及发布前复核已声明配置的独立快照。未声明键变动不重启，有效键从 old 改 new 再删除依次返回 old、new、missing。嵌套布尔值变成整数也刷新。插件可见的嵌套副本与宿主快照分离，快照不进入实例 repr，清理时释放。
3. **日志脱敏**　修前嵌套映射和序列中的合成字符串直接进入日志，命名参数格式化还会导致注册失败。[context.py](../../src/coding_agent/plugin_runtime/context.py) 递归提取敏感值，在标准日志格式化后遮盖原值与转义表示。验证字典直接输出、列表、元组、换行、非 ASCII、%s、%r、%a、%d 和命名占位符，合成标记及测试数值均未出现。这里只保护宿主提供的 ctx.logger 对已知值的输出，不能阻止受信 Python 自行编码、拆分数据或绕开该日志接口。配置验证范围限常规无环数据。
4. **批末撤权**　修前和修后均通过。先激活并投递一次事件，再由同批后续插件撤销项目信任。分别向组和保存的旧实例再次投递，记录始终为 start、event、stop，清理一次。原四个整项目及单插件撤权场景也已复跑。

本轮沿用上文隔离目录和虚拟环境。协议、内置、提示、旧扩展、包、审批、构建、委派、配置、安全和 RPC 定向 300 通过、2 未选。扩大回归 `tests/agent_core tests/coding_agent -k 'not live'` 1209 通过、18 跳过、62 未选，仅 FIX-023 三项失败。AI 和评测离线 58 通过、8 未选。集合有重叠。本轮未重复请求线上 API，未启动次日开发。

## 09 首轮独立审核返修

首轮审核未通过。以下保留首轮返修和验证记录，第二轮返修后最终独立审核通过。用相同的 15 项用例检查首轮候选和返修副本，修前 13 失败、2 通过，修后 15 通过。修前通过的是整组卸包与真实三入口对照。

- [包卸载](../../tests/coding_agent/test_packages.py)记录包索引目录与包名。整组及单实例借入、已保存的轮次绑定都重新核对当前启用记录与指纹。卸载后不能调用 package_echo，后续轮次没有旧命令或工具，原宿主刷新时仅清理一次。
- [旧入口与三入口验收](../../tests/coding_agent/harness/test_builder.py)覆盖禁用 project.legacy 后的单实例和整组借入、普通聊天刷新、贡献清空及一次清理。真实 CLI run、SDK AgentSession.submit 和 RPC submit 使用相同配置，核对工具声明和提示一致、执行绑定独立。用输入预算在模型请求前停止，SDK 已创建会话，本次未访问线上模型。
- [检查模式](../../tests/coding_agent/plugin_runtime/test_registration.py)保留正常轮次的工具声明。自有和借入实例的检查轮次均拒绝 write 及插件 ping，正常轮次仍执行安全回调。仅检查仍会导入和注册已授权的 Python 代码。
- [执行期限](../../tests/coding_agent/plugin_runtime/test_permissions.py)覆盖无扩展与借入场景。正常结束和取消先关闭轮次绑定，再由所有者清理实例。异步安全回调返回后再次检查轮次，后绑定的委派工具也使用同一执行范围。已开始的外部操作仍由原工具的取消机制处理。
- [技能目录](../../tests/coding_agent/builtin/test_resources.py)在构建时按目标配置重新发现，只有完整快照一致才沿用借入目录。跨工作区、撤销技能信任、no_skills 均无法预览、展开或通过旧授权读取项目配置指向的外部合成技能。代价是借入时也要扫描技能来源。工作区内普通文件仍按原文件权限读取。

按上文环境运行。首次专项漏加虚拟环境 bin，系统找不到 python，审批取消用例等待子进程超时。恢复 PATH 后该项单跑通过。指定工作区与干净基线加候选补丁的副本均为专项 320 通过、1 跳过、2 未选，含 SDK、技能读取、包、旧扩展、审批与委派。独立副本全 tests 排除 live 后 1277 通过、14 跳过、70 未选、3 失败。干净 8d2d571 同环境单跑这三项，剪贴板及两项终端按键的异常与断言完全相同，仍归 FIX-023。未运行第二天功能或在线测试。

## 09 第二轮独立审核返修

上轮候选 `0447b277` 允许正常轮次借入仅注册、未激活的单实例。在独立控制用例中，激活会失败和执行前已撤权两种情况下，旧工具仍返回成功。整组借入的两个对照通过。

[扩展借入检查](../../src/coding_agent/core/extensions.py)现在要求已加载模块处于激活状态，执行轮次按当前配置重新加载预览实例。[提示渲染](../../src/coding_agent/prompts/builder.py)单独调用 `extensions_authorized`，仍核对来源、选择、配置和授权，保留已授权的预览提示。中间副本漏掉这处调整，提示预览与请求一致性测试失败，最终副本已补齐并通过。[新增 8 项回归](../../tests/coding_agent/plugin_runtime/test_registration.py)覆盖单实例与整组借入、激活失败、执行前及运行中撤权、正常执行和清理。

基于上轮候选仅叠加上述三处代码与测试，保留基线预算实现。独立副本已核对模块路径，未导入原工作区源码或分词模块。控制用例从 2 失败、2 通过变为 4 通过，另有旧入口与 wheel 借入 4 通过。macOS、Python 3.12、200 列、短临时目录下运行 `pytest -q tests -k 'not live'`，1287 通过、14 跳过、70 未选、1 失败。唯一失败为 `test_clipboard_image_reports_no_image`，在干净 `8d2d571` 同环境复现。FIX-023 的两项终端按键测试本次在基线和候选均通过。本轮未运行在线或 Windows 测试。

## 首日交接时的复验计划（历史）

按[第二阶段计划](../tasks/20261218-tasks.md#20261218-16)接入完整事件和决策 Hook，再验证取消、审批及参数变更后重新检查。接入配置覆盖与预设后复验三入口、会话恢复、缺失版本、撤权、Minimal 和 Review 的直接及间接写入限制。完整子任务、管理界面、插件状态与服务依赖仍属后续范围。未覆盖 Windows、原生终端按键联验、其余在线用例与远程插件生态。FIX-023 仍开放。

<a id="stage-two"></a>
## 第二阶段集成验收 · 2026-12-19

父版本 `8f78074`。16～19 原六例在两份副本通过，联合 138 通过。20～22 修复欢迎页、打开及历史分叉的 Plan 限制后，独审 floor 47 通过、controls 56 通过，套件有重叠。24 另修复连续重载时丢失技能快照，并将内置命令路由移到静态清单。第二阶段集成候选待独立复核。

设计、台账各 180 个编号，集合一致且无重复。首阶段 94 HAR、6 BPL，第二阶段 65 HAR、6 BPL 已勾选。剩余 9 个 HAR-11-01～09 属于任务 23。委派和 Plan 调用宿主，Todo 和记忆各自使用存储，Review 通过预设与工具表工作。没有插件请求另一插件提供服务，保留待排期。勾选数为交付追踪，不代表每个环境都已实测。

### 架构验收逐项记录

按[设计顺序](../design/plugin-harness.md#acceptance)列出。测试相对 `tests/coding_agent/`。

1. 工具注册。插件通过 `ctx.tools.register` 加入实际工具表，`plugin_runtime/test_registration.py` 校验归属、整体回滚和撤权，无需修改主循环。
2. 命令注册。`test_plugin_commands.py` 经聊天调用外部 echo 和临时内置 sample，清单提供名称与说明，分发无需逐项写入 CLI。
3. 提示注册。`prompts/test_sections.py` 检查动态、静态、条件段的顺序和实际请求，插件无需修改构建器。
4. 内置插件。`builtin/registry.py` 声明 ID 和能力，各类入口经 `register_plugins` 注册。Usage Monitor 的命令经真实聊天测试，缺失用量保持未知。
5. 受信插件。`plugin_runtime/test_discovery.py` 在独立目录放置清单与 Python 入口，无授权不导入，获授权后宿主加载。
6. 禁用 Shell。`builtin/test_groups.py`、提示段测试和隔离检查核对模型声明、提示和分发均无 Bash，伪造调用未创建文件。
7. 只读。隔离检查保留 read，edit、write 查找失败，实际伪造请求不能改变样本。
8. Minimal。`harness/test_presets.py` 与隔离检查确认请求只有 read，读取成功，命令快捷方式和模型写入被拒绝。
9. Review。`builtin/test_review_memory.py::test_review_copy` 从聊天及 SDK 读取文件，拒绝写入、Shell 和委派，前后文件快照一致。搜索关闭时不强开。
10. 加载失败。`test_plugin_commands.py` 和 `test_extension_runtime.py` 校验来源、脱敏、激活回滚和同根授权复核。
11. 重载。旧扩展运行中延迟切换，空闲重载不重复注册，清理旧实例。`test_ui_settings.py::test_chat_reload_applies_then_reports_no_change` 验证连续重载保留比较快照。
12. 恢复。`harness/test_presets.py` 覆盖缺失、版本变化、撤权和必需插件注册失败，拒绝时不先追加追问。审批否决保留请求，旧异步任务无法访问下一轮状态。
13. 组合。`test_cli_and_sdk` 从 CLI、SDK 和分叉恢复覆盖 Coding、Minimal、Review，共用构建器。`harness/test_builder.py` 另测 CLI、SDK、RPC 默认组合。
14. 真实任务。仅发送合成订单、价格、看板及标准工具上下文。配置模型在独立 HOME 与工作区读三份输入，写汇总、改看板、回读两份输出。独立脚本检查完成状态、步数、工具范围、输入未改、文件集合、逐项净额、看板和回读。茶 375、墨 420、笔 210，合计 1005 分，保留 owner 和 revision。禁用子进程，不加载项目扩展和技能。
15. 对照。迁移前 `996719a` 与候选各 4 步、7 次工具调用，均通过上列 8 项检查。输入/输出 Token 分别为 5473/677、5157/686。最初隔离进程返回 403，保留系统网络设置后重试成功。单次样本不作性能推断。

### 回归范围

macOS，原项目虚拟环境、200 列、短临时目录，在独立导出中运行 `python -m pytest -q -k 'not live' tests`，确认导入各自源码。迁移前 1142 通过，第二阶段 1386 通过。两版各 14 跳过、70 未选，均仅 `test_input_shortcuts.py::test_clipboard_image_reports_no_image` 失败。macOS 返回仅支持 Windows，断言期待空图提示，沿用 FIX-023。独审用例、专项与权限检查另跑 67 通过，未并入全量计数。Windows、原生终端按键、其余在线覆盖、远程插件生态和未触发的服务依赖不在本次结论内。
