# Beta 截图与工具选择离线核查

2026-12-21，macOS，codex/plugin-harness @ 21f5988。保留开工前提示词、权限与其他工作树改动。待审核，未暂存、未提交、未推送。

## MOD-05.2、TOOL-01、CTX-05

- 文件插件在模型声明图片输入且权限和预设允许时发布 [read_image](../../src/coding_agent/core/tools/read_image.py)。原附件入口只有文件头检查，增加 Pillow 供工具验证格式和实际解码，保留原入口 GIF 兼容性。复用限长加载、真实路径权限、磁盘取消等待和图片侧车。
- 核心循环保存工具结果与图片，结束事件只给文本和元数据。应用按完整调用批次构造请求，先配对工具结果，再附加标记来源的图片。模型切换时省略文本模型无法接收的历史工具图，用户主动附图继续执行原有拒绝规则。没有自动截图或切换服务。
- [专项测试](../../tests/coding_agent/test_beta_vision.py) 检查有效格式、损坏、伪后缀、大小和像素边界、链接越界、权限、取消、批次配对、超预算、附件字段缺失、源图删除后恢复和切换。脚本指定读取截图、修改 CSS，独立断言请求结构和文件内容。

## HAR-07、BPL-01、CTX-01

- coding 默认开放文本文件工具和命令，图片受能力限制，搜索受 discoveryTools 限制，Todo 依赖显式选择，Skills 依据信任和发现配置。minimal 仅 read，review 只允许 read 及已开启的搜索工具。聊天可另有委派，受宿主限制。
- 三个预设逐一比对 /plugins、/tools、/prompt sections、/capabilities 和捕获的请求声明。/plugins info 展示静态声明，/tools 只列开放工具并标记同名调用请求，不能据此认定执行成功。轮次内执行前后复查权限，过期绑定不可重用。
- 补充符号查找、缺少搜索工具时的只读命令路径和构建测试指引。保留已有局部编辑、完整写入与审批要求。简单任务可跳过 Todo，验证取消后旧绑定不能标完成。技能仅展示匹配依据，按需读正文。首次测试把修改正文误当目录撤权，改用替换目录身份核验。现有冲突、撤权、卸载及预设恢复测试纳入专项。

## 验证和失败记录

隔离源码副本，空 HOME、独立 TMPDIR、短 pytest basetemp、COLUMNS=200，清空继承变量后提供虚拟环境和 rg 路径。仅复制测试需要的 evals 模块、夹具和现成冻结测量文件。未加载项目凭据，未重跑历史基线。

1. 初次收集缺 evals 出现 6 项错误。补齐后首次全量 1432 通过、78 跳过、28 失败。规划模式展示未开放工具名触发 [FIX-028](../fix/README.md#fix-028) 10 项，改为只报数量。另有长路径导致审批菜单折行 7 项、缺 rg 1 项、缺冻结文件 9 项、既有剪贴板 1 项。短路径、补齐依赖和只读数据后复验。
2. 隔离全量 `python -m pytest -q`，1474 通过、76 跳过、1 失败（91.34 秒）。仅 [FIX-023](../fix/README.md#fix-023) 的 test_clipboard_image_reports_no_image，macOS 提示仅支持 Windows，断言期待没有图片。两项终端按键测试本次通过。
3. 全量之后清理预检重复逻辑与预算辅助函数，标注图片为非可信工具输出，补充权限、取消、恢复及三预设请求检查。最终新增专项 20 通过。扩大至 test_beta_vision、test_image_input、test_plugin_commands、prompts、test_skill_read、builtin、harness、plugin_runtime、test_permission_modes、test_skill_discovery 和 test_input_shortcuts，使用 `-k 'not test_clipboard_image_reports_no_image'`，358 通过、1 跳过、1 排除。两次统计有重叠。uv lock --check --offline 通过。git diff --check 仅原有 .gitignore 文件末尾空行告警。
4. 未验证付费模型、真实视觉识别、模型自主选工具与冗余调用变化、Windows 剪贴板或真实跨平台终端。离线请求捕获不用于评判视觉效果和任务成功率。

## 截图路径与重复失败

- 20261221-08 / FIX-029。现场会话 8fd691c6 第 27 步同批访问三张工作区外裁剪图。保留真实路径、链接和授权检查，文件插件提示在获准生成截图时使用项目内的 `.li-checks/`。越界时给出工作区、请求路径和相对路径示例。未授权读取仍会失败，不自动搬运外部文件。
- 20261221-09 / FIX-030。失败签名包含工具、规范化参数和稳定错误标识。成功与审批规则不变。对整批失败按原顺序与消息边界核对，避免同一组不同目标无限重复。chat 在 no_progress 后提示核查结果并用 /new，不建议恢复已停止会话。
- 修前在隔离副本运行 test_beta_vision 和 test_parallel_tools 的 denied_screenshot、identical_failure 用例，3 失败、2 通过。修后同组 5 通过。增加不同工具、不同批次边界与恢复后重复相同失败批次验证。最终隔离专项 145 通过（tests/agent_core 和 coding_agent 下的 test_beta_vision、test_parallel_tools、test_step_limit_chat、test_tool_progress_retry、test_permission_modes、test_session、test_convergence）。模拟请求确认三份拒绝结果全部回传，随后读取工作区内截图可发图，未实测模型是否自行选择建议路径。
- 修后隔离全量 pytest 1486 通过、76 跳过、1 失败（92.55 秒）。仅既有 FIX-023 的 macOS 空剪贴板断言失败。全量副本建立后补充的 3 个边界测试计入上述专项，统计不相加。未请求付费模型，未重跑历史基线，未修改现场会话。待审核，未提交。
