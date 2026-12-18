# 默认 Agent 构建与轮次能力

2026-12-18，codex/plugin-harness，基线 996719a。对应[设计 HAR-01](../design/plugin-harness.md#har-01-agent-harness-统一组装) 和日任务 20261218-06。首轮审核退回，返修自测完成，待复审，未提交。

## 交付范围

- HAR-01-01～05　应用层新增 `harness/{builder,runtime,capabilities,workspace}.py`。配置解析沿用 `Config.from_env`，保存项目覆盖前的运行参数，跨工作区时按目标项目授权重新应用项目设置，保留环境覆盖。直接构造的 SDK 配置沿用宿主参数。仅验证默认组合。
- HAR-01-06～10　从 `app.py` 提取工具、扩展和提示词组装。通用注册表支持遍历，轮次复制工具声明并独立绑定 Bash、委派回调。展开输入的预检和执行复用同一快照。退出时释放自有激活实例，借入实例由宿主管理。独立摘要检查沿用只注册模式。
- HAR-01-11～12　CLI、SDK、RPC 通过应用入口共用轮次构建。恢复、追问、审批继续、压缩及分支检查绑定会话工作区。压缩和分支检查纳入技能目录与写入限制。详见[架构](../design/architecture.md#入口与数据流)。

## 验证记录

macOS，Python 3.12。离线回归在无项目 .env 的临时工作目录运行，使用项目 .venv 的 Python，将其 bin 加入 PATH，PYTHONPATH 包含仓库及 src，TMPDIR=/tmp，测试目录以绝对路径传入。

- [新增测试](../../tests/coding_agent/harness/test_builder.py)覆盖三入口同配置、同工具声明和提示词，跨轮规则变化、写入限制、取消所有权、显式拒绝和跨工作区恢复、压缩、分支检查。三入口比较以预算溢出在请求前停止。摘要路径的本地检查只验证绑定。
- 定向 pytest 选择 harness 及 test_app、resume_app、skill_refresh、turns、parallel_tools、branch_summary、config、rpc、approval、extensions、manual_compact、context_compact、extension_runtime、p1_tools、delegation、file_references、prompt_templates、model_metrics，使用 `-k 'not live'`，271 通过，5 未选。
- 真实 API 单独通过三例。test_resume_live 中的 test_live_resume_keeps_workspace_history_steps_and_does_not_repeat_edit 验证恢复不重复编辑。test_manual_compact 中的 test_live_manual_summary_can_continue_with_saved_context 验证压缩后继续。test_branch_summary 中的 test_live_branch_summary_retains_abandoned_knowledge 验证分支摘要保留信息。
- 扩大回归 `pytest tests/agent_core tests/coding_agent -k 'not live'`，1090 通过、18 跳过、62 未选、3 失败。用 git archive 导出 996719a，在同一虚拟环境单独复现三项失败，见 [FIX-023](../fix/README.md#fix-023)。定向用例包含在扩大回归内。

实施时先后发现技能扫描参数传错、工具遍历触发恢复测试的执行守卫、提示词提前读取影响 RPC 取消时序、单扩展实例及内部预检测试签名不兼容。分别修正调用、改用注册表遍历、延迟并缓存首次提示词、兼容独立实例和更新测试入口。首次扩大回归有 16 项失败，除上述兼容问题外还受启动配置及终端环境影响。短临时路径避免终端换行影响，隔离启动目录后复测，补齐虚拟环境 PATH 后审批进程取消测试通过。

未覆盖 Windows、其余在线用例和非默认预设。预设接入后需复验入口一致性。插件激活失败回滚等后续事项沿用原排期。

## 审核复测

2026-12-18，用户要求自行审核。独立复跑上列定向测试，271 通过、5 未选。补充使用临时目录、独立 HOME 和本地测试扩展进行下列离线检查，未请求模型。审核不通过，未提交。

1. [FIX-024](../fix/README.md#fix-024)　A 的 runtime.modelMaxRetries 设为 7，B 无项目设置。在 A 调用 Config.from_env(workspace=".", trust_project_resources=True, trust_project_extensions=True)，切换进程目录到 B 后绑定 B，得到 7 和 True。保留 A 绝对路径作对照得到 2 和 None。将绝对路径配置用 replace 改为 B 后再绑定也得到 7 和 True。
2. [FIX-025](../fix/README.md#fix-025)　用户设置允许 A，激活项目工具 sample，再将持久决定改为拒绝。相同配置下 Builder 借入旧组时仍注册 sample，新加载则不注册。范围为直接借入实例的 SDK 路径，未据此推断 chat 刷新失效。
3. [FIX-026](../fix/README.md#fix-026)　项目扩展登记激活和清理回调，在同步激活回调写标记后主动抛出 CancelledError。进入轮次失败，激活标记存在，清理标记缺失。原测试只在进入轮次后取消。与 07 的失败回滚范围相关。
4. [FIX-027](../fix/README.md#fix-027)　无环境重试覆盖，A 的 from_env 配置经 replace 指定重试为 0 后绑定 B，结果为 2。此项涉及 SDK 宿主配置优先级。

复审应验证目标项目独立解析、借入前复查授权且不清理外部实例、激活期间取消的自有资源释放和宿主显式覆盖。

## 返修复验

2026-12-18，沿用上述隔离目录与虚拟环境。仅返修 06，未暂存、未提交，待复审。

[回归测试](../../tests/coding_agent/harness/test_builder.py)先用 `-k 'rebind or revoked or during_activation'` 复现 6 项失败。相对路径切换及 replace 均得到 7 和三项 True，组和单实例均暴露 extension_echo，取消日志只有 activate，SDK 重试从 0 变成 2。

- FIX-024、027　Config 保留解析时的绝对工作区与运行参数。跨项目清除一次性许可，按目标授权读取配置，保留显式禁止。与解析快照不同的 SDK 参数不再交给项目覆盖。验证切换后得到默认 2 和三项 None，显式 0 在往返切换后仍为 0。replace 传入与当前值相同的值无法通过快照区分。
- FIX-025　首次修正后定向 276 通过、1 失败、5 未选。test_scoped_registry_does_not_expose_extension_named_ls 暴露带路径的 SDK 独立工具被误拦。新增复用已构建运行时的两例也先失败。加载器登记项目根，每轮借入前复查项目授权，保留宿主独立注册能力。撤权后无扩展工具，外部实例仍激活，仅在宿主退出时清理一次。
- FIX-026　激活取消先清理当前实例再传播，加载器回收已加入的自有实例。项目入口日志为 activate、cleanup。另在临时目录对包刷新函数注入取消，已激活的包先于本地入口清理，未验证真实多包安装流程。

最终复跑同上定向集合 279 通过、5 未选，含 harness 13 项。扩大回归 1098 通过、18 跳过、62 未选、3 失败，失败节点与 FIX-023 的剪贴板及两项按键用例一致。未重跑真实 API，未覆盖 Windows 及非默认预设。首轮在线结果仅代表当时版本。

## 二次复审

2026-12-18。FIX-024～027 的原复现用例及定向集合 279 项通过。追加 FIX-024 场景时发现，配置建立后父目录新增 .git，重新解析旧路径会把旧授权带给新项目根。保持原路径、改绑父目录和复用已构建运行时三例均先失败。返修后保留配置建立时的项目根，重绑时按新根解析，旧运行时在加载扩展前拒绝新轮次。三例均通过。

- 按上列隔离环境定向复跑，282 通过、5 未选。另从基线 996719a 仅选取本任务的文件和差异导出独立副本，排除原有分词和输出预算变更，再次运行同一集合，282 通过、5 未选。
- 工作区扩大回归 1101 通过、18 跳过、62 未选。仅 FIX-023 的三项基线失败。工作区另跑上述真实 API 恢复、手动压缩、分支摘要三例，全部通过。
- 默认组合复审通过。未覆盖 Windows、非默认预设、真实多包安装。SDK 通过 replace 写回同值仍无法与原配置区分。提交范围不含本地台账、独立预算与分词修改，提交编号见本地台账。
