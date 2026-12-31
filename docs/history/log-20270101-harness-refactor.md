# 三层架构与插件化重构验收

[功能状态](../product/features.md) · [启动组合](../product/manual.md#harness-profile) · [服务接口](../spec/harness-services.md) · [迁移任务](../product/roadmap.md#harness-refactor) · [原始基线](log-20270101-harness-baseline.md)

## 变更范围

在独立工作树 `codex/refactor-harness` 上从 `7a83d18` 开始。设计提交 `0e844fe`，合入本地功能分支 `1afbf7a` 得到 `b3c82ef`。两处合并冲突位于文档，合入后的 `src` 和 `tests` 与该功能分支一致。以下源码比较使用 `b3c82ef`，避免将任务组、项目记忆和知识库带来的变化算入服务重构。

| 步骤 | 验证对象 | 证据入口 |
| --- | --- | --- |
| HAR-R0 | v1、v2 Bash 和 MCP 的 12 个完整记录前缀、截断尾行、审批标识和未决请求 | [固定样本和回放](../../tests/coding_agent/test_session_log.py) |
| HAR-R1 | 声明和选择、缺失和歧义、版本和作用域、循环依赖、激活中断和逆序回收 | [依赖解析](../../tests/coding_agent/plugin_runtime/test_services.py) |
| HAR-R2 | 模型、预算、循环、工具表和存储提供者替换，漏调前置决策、错参、重复执行和伪造工具结果 | [启动组合](../../tests/coding_agent/harness/test_profiles.py) · [执行保护](../../tests/coding_agent/harness/test_logged_tools.py) |
| HAR-R3 | 同一回放逻辑、持锁绑定、临时会话、父子安全事务和旧审批 | [存储边界](../../tests/coding_agent/test_session_storage.py) · [审批](../../tests/coding_agent/test_approval.py) |
| HAR-R4 | 命令、工具、声明和提示的归属与禁用，外部同名命令不取得特权 | [内置贡献](../../tests/coding_agent/builtin/test_contributions.py) |
| HAR-R5 | 子任务与任务组独立编排，项目命令在加载、执行、提交和重新授权时复核 | [项目开关](../../tests/coding_agent/builtin/test_project_plugins.py) · [同一父会话](../../tests/coding_agent/test_features_integration_live.py) |
| HAR-R6 | CLI、SDK、RPC，磁盘重开、内存追问、启动事件与错误处理 | [真实入口](../../tests/coding_agent/test_harness_live.py) · [RPC](../../tests/coding_agent/test_rpc.py) |

原工具与模型协议保留。`agent_ai` 不依赖应用，`agent_core` 增加串行工具调度选项。`coding_agent` 负责服务解析、宿主授权和应用入口。`app.py` 从 1,346 行减至 745 行，子会话和任务组编排独立。普通项目插件不能替换受信宿主。工作流和调度按单独的产品计划跟踪。

## 离线回归与独立审核

macOS、Python 3.12.16，虚拟环境按锁文件安装，使用独立 HOME、短 TMPDIR、虚拟环境 PATH、200 列终端和本机浏览器缓存。未注入真实模型参数。完整源代码树在测试时和主工作树隔离。证据位于本地 `output/20270101-refactor/`，未纳入版本控制。

- 早期运行在发现检查点过早清除发送视图后中止，113 通过、18 失败、6 跳过。修复后覆盖正常、200 步与恢复，重新运行全仓得到 2,137 通过、99 跳过。加入更多用例后全仓 2,179 通过、102 跳过。几次运行的用例重叠，不合并计数。
- 最终源码提交 `1992c32` 对应 `release.xml`。全仓离线收集 2,285 项，2,183 通过，102 跳过，0 失败，耗时 372.62 秒。按测试类与用例名核对，重构起点原有 1,905 项通过、92 项跳过的结果均未变化，新增 278 项通过、10 项跳过。102 项跳过中有 20 项另在真实模型环境通过，余 82 项未覆盖。
- 独立审查发现[替代循环遗漏决策](../fix/README.md#fix-174)、[内存截断尾行](../fix/README.md#fix-175)、[无效初始端点](../fix/README.md#fix-176)、[RPC 缺少启动事件](../fix/README.md#fix-177)和[停用记忆后入口仍显示](../fix/README.md#fix-178)。各自先复现后加入回归。RPC 另核验错误会话 ID 不得进入事件回调或用作运行结果。
- 独立复验的 R2/R4 组合为 401 通过、4 跳过，R3/R4 为 658 通过、20 跳过，R5 为 324 通过、1 跳过。最后两个修复涉及的入口、事件与保护用例另有 100 通过，见 `guards.xml`。 服务、配置和入口独立复验 310 通过、4 跳过。会话存储提交 `497785c` 的独立暂存快照通过 62 项。

安装包在源码临时副本通过 `uv build --offline --wheel` 构建。首次比对包来源时，macOS 的 `/tmp` 符号链接造成路径字面不一致。按真实路径复核后，确认所有源模块在 wheel 内，从解包目录加载三个包，成功运行 `--profile reader services`。未修改系统安装。 从手册与设计文档中提取三个 TOML 组合，逐一运行 `services` 核对选择，SDK 示例的预览仅开放 `read`。

复验命令在已准备独立用户目录的工作树执行。请保持接口凭据与工作项目隔离。

```bash
uv run --frozen --all-extras python -m pytest -q --tb=short
uv run --frozen --all-extras python -m pytest -q tests/architecture \
  tests/coding_agent/plugin_runtime/test_services.py tests/coding_agent/harness/test_profiles.py \
  tests/coding_agent/harness/test_logged_tools.py tests/coding_agent/test_session_log.py \
  tests/coding_agent/test_session_storage.py tests/coding_agent/builtin/test_project_plugins.py
```

## 真实 API 验证

只对临时项目与合成资料执行。默认端点的首次最小会话失败，存储记录为 `PermissionDeniedError`，随后以短请求检查该端点两种已配置模型，均观察到 HTTP 403。没有重试同一任务来掩盖失败。另选用户已配置的兼容端点及其独立凭据和模型，完成 26 次成功的 pytest 用例执行，去重后 20 个用例。含首次失败共 27 次用例执行。连接检查和下方对照试验另计。没有改写用户设置或转发原端点密钥。

| 本地记录 | 用例结果 | 核对事项 |
| --- | --- | --- |
| `live-minimal.json`、`live-minimal2.json` | 首次失败，改用可用端点后 1 通过 | CLI 只声明 `read`，读入随机标记，SDK 同会话追问。故意缺失模型服务后没有新增请求，日志可读 |
| `live-integration.json` | 10 通过 | 修改后恢复、写入后检查点失败、取消、批准与拒绝、手动摘要、分支摘要、分批摘要、子角色切换模型、三项功能联动 |
| `live-temporary.json` | 2 通过 | SDK 和 RPC 串行循环，在删除文件后从历史追问，未生成磁盘会话目录 |
| `live-project.json` | 9 通过，其中 2 项复测 | 普通 Chat 重开，记忆、检索、带引用问答、问答途中失效、组员并发与停止，复验三项联动和临时 RPC |
| `live-release.json` | 4 项复测通过 | 对事件所属会话进行校验后，复测最小会话、SDK、RPC 和父会话联合用例 |

## 对照与回退

`har-r6-offline.json` 记录独立工作树的命令、摘要和耗时。默认、coding、minimal、review、review 加搜索、coding 加搜索与委派共六组，比较工具顺序和模型声明、提示文本与段落、预设摘要，均一致。CLI 帮助启动共 12 对样本，中位数从 327.74 ms 到 337.54 ms。默认预览 30 次中位数从 1.8615 ms 到 1.8575 ms。两项均为本机观察。

`live-timings.json` 以同一临时工程和固定文本分别运行基线与重构代码一次。两次都正确返回文本，均为 2 个模型请求、1 次读取、1,076 个输入 token、44 个输出 token。首个正文事件分别在 753 ms 和 1,021 ms，总耗时分别为 767 ms 和 1,030 ms。包含网络和工具等待，单对样本不能推断性能趋势或计费金额。

回退用三份带预设的旧会话和一份未决工具日志，按旧版、新版、旧版、新版交替验证。改名不改变端点和预设绑定，未决请求始终拒绝重放。缺失模型服务时既有日志仍可读且字节未变。回退须停用新运行，在隔离副本上用 `b3c82ef` 复核，不能对同一会话双写，不能重试副作用未知的操作。自定义宿主服务绑定不承诺向旧版可写兼容。

## 验证边界

真实服务只覆盖配置可用的兼容端点。其他协议的本地测试不能证明其线上可用性。未在 Windows、Linux、真实外部终端或缺少的官方分词文件上完成相同验证。未核实平台计费。工作树交付不包含推送、发布或合入主分支。
