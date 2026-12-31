# 独立功能插件迁移设计核验

[独立插件与组合](../design/plugin-packages.md) · [Todo 迁移试点](../design/plugin-todo-pilot.md) · [HAR-R7～R15 计划](../product/roadmap.md#plugin-migration) · [上一阶段验收](log-20270101-harness-refactor.md)

**范围。** 用户指定先编写文档。以 `codex/refactor-harness` 的 `a909d2b` 为基线，登记九步迁移顺序、设计取舍、验收和回退条件。未改源码、测试、配置、依赖或安装包，未发出模型请求。文中 TOML 是提案样例。现有可执行接口以[服务契约](../spec/harness-services.md)为准。

## 实测现状

**缺少 Todo 的影响。** 在独立 HOME、工作区和 Python 进程中，用 `sys.modules[目标模块] = None` 分别模拟两个包无法导入。每一列使用新进程。预览用 `AgentBuilder.build` 选择 `minimal`，进入 `turn([], activate=False, discover_mcp=False)` 读取注册表。连接配置指向本地占位地址，预览不发送请求。

| 导入条件 | 导入 `coding_agent.cli.main` | 导入 `coding_agent.sdk` | 最小会话预览 |
| --- | --- | --- | --- |
| 原样加载 | 通过 | 通过 | 只出现 `read` |
| 缺少 `coding_agent.builtin.todo` | 通过 | 通过 | [工具集中导入](../../src/coding_agent/builtin/contributions.py#L37)报 `ModuleNotFoundError` |
| 缺少 `coding_agent.tools.todo` | 通过 | 通过 | 由同一集中导入进入[旧注册入口](../../src/coding_agent/builtin/todo/__init__.py#L3)，再报 `ModuleNotFoundError` |

即使 Todo 未被选中，构建工具表仍会尝试导入它。只跑启动和帮助检查会漏掉该依赖。此处仅模拟模块缺失。物理移除目录、重建并独立安装 wheel、完成真实读文件与追问属于 [R9 验收](../design/plugin-todo-pilot.md#checks)。

**现有行为回归。** 使用重构工作树的 Python 3.12 虚拟环境，隔离用户目录和临时目录，不注入凭据。以下范围 111 项通过。测试覆盖现有依赖方向、命令贡献、Todo、Plan、发现、注册、服务解析和启动组合，不能用来证明新目录已经可独立安装。

```bash
.venv/bin/python -m pytest -q --tb=short -p no:cacheprovider -rs \
  tests/architecture \
  tests/coding_agent/builtin/test_plan_todo.py \
  tests/coding_agent/builtin/test_contributions.py \
  tests/coding_agent/plugin_runtime/test_discovery.py \
  tests/coding_agent/plugin_runtime/test_registration.py \
  tests/coding_agent/plugin_runtime/test_services.py \
  tests/coding_agent/harness/test_profiles.py
```

## 文档核验范围

核对 HAR-R7～R15 的顺序、优先级和前置任务。三个 TOML 样例只做语法、标识与来源比对，另用现有读取器确认 `bundles` 尚不受支持。核对本地链接、锚点、表格、源文件引用和 Git 差异。源码实施从 R7 的清单、依赖边界及对照样本开始，默认装配保持不变。

## HAR-R7

在 `a909d2b` 独立副本分别移走两个旧 Todo 目录，均能导入 CLI/SDK，命令和最小轮次失败（FIX-179）。初次采集混入上级项目规则，固定合成项目根后重采。默认、Coding、minimal、review、开启检索的审查、带委派的编程以及 Todo 开关共八组的摘要、工具顺序、参数、来源、命令和提示与本树一致。新旧各 5 项[兼容验证](../../tests/coding_agent/test_plugin_compatibility.py)覆盖旧键、审计、临时数据。

随包放置未挂载的 Todo 声明。清单错误与架构检查 24 项通过。离线构建 wheel 并在全新环境以 `python -I` 读取包内声明，来源、版本、工具与受限键一致。保留本地 `output/r7` 下的结果。

## HAR-R8

沿用外部来源授权和生命周期。将发行包候选接入静态描述与注册校验，在发布前核对登记批次。分开历史保留名与可调用表，检查同一会话重新持锁后旧操作不可复用。首轮 304 通过、1 跳过、5 失败。去除存储到扩展装配的反向依赖并隔离终端环境后，架构、插件、内置、预设等 314 通过、1 跳过。新增缺失依赖与来源替换后挂载专项 6 通过。独立 wheel 仍有旧清单 16 项，新目录未激活。

复审另发现旧入口在激活时登记保留工具，以及发行清单覆盖宿主命令的问题（FIX-181）。补查激活和最终发布，绑定锁期限（FIX-180）。R8 独立复审 142 通过。

## HAR-R9

**Todo 先行。** 将清单、入口、工具和命令放到 [plugins/todo](../../src/coding_agent/plugins/todo/plugin.py)。宿主按声明绑定命令读取与工具读写，按作用域限制工具。48 项离线检查通过。安装副本只移走发行目录和装配引用。完整、显式禁用、实删三份源码和三个独立安装环境分别验证命令、预览、旧回调和会话可读性。后两者拒绝向绑定的旧记录追加，请求数为零。实删包不含实现，也没有导入它。FIX-179 复验通过。

**真实调用。** 旧版 Todo 和最小读取各 2 次请求，实删版旧会话追问 1 次，新会话读文件 2 次，去掉文件追问 1 次，装回更新待办 2 次。总计 10 次 HTTP 200，均在隔离项目。三个会话累计输入/输出 token 分别为 2687/261、1753/104、1740/97。旧版可读 `done` 并改名，新版再开成功。另一次使用旧期望 `pending` 的离线核对失败，调用时清单已为 `done`，保留失败记录。九份暂停、未决与审批样本跨版对照通过。证据在本地 `output/har-accept/r9` 和同前缀各构建目录。

**其余命令。** 通过试点后迁入 Plan、Review、Usage Monitor。命令帮助来自清单，切换规划、选择预设、查看计量由受信装配表单独允许。更新仍依赖旧 ENTRIES 的注入测试。新 wheel 静态加载四份描述，八组对照均一致。

R9 四插件的架构、命令、提示、预设、权限和工具等回归 194 通过。

## HAR-R10

文件、搜索、Shell、Web Fetch、Web Search、Browser 与 MCP 均按独立清单装配。宿主保留受限参数注入、网络和审批授权。公共输出转换供 Web 和 MCP 使用。修复 FIX-182，审批通知返回后再核对来源和权限。首轮 211 通过、14 跳过、2 失败。分开静态目录和接口装配以消除依赖环。原作用域用例允许未启用搜索时复用 ls，按历史保留名约束改为拒绝，另加普通扩展名的正例。扩大复测 234 通过、17 跳过，另测挂载 10 通过。

新工具样例初测 17/18，通过修正后扩展到 27/27，包括 11 个目录逐个移除、空业务安装、入口与清单替换、重复与取消。样例资源三次取得、三次释放。独立轮次八组对照一致。新 wheel 内 11 份清单，PDF 工作者路径可用。证据在本地 `output/r10b.xml` 与 `output/har-accept/pre10-*`。

## HAR-R11

四个功能目录分别持有项目记忆的存储规则与建议、知识库索引和问答、角色及单项委派、只读组协调。宿主通过 `private_answer` 负责计量、受控模型调用和取消，通过 `delegation@1` 连接组与单项操作。注册记忆工具时仅传工厂与提示回调，发送前重新核对已有私有内容。角色选择、预设摘要与旧命令帮助的八组快照一致。

第一轮 429 通过、13 跳过。新增缺少委派插件的命令检查及知识库复测 26 通过。干净安装 15 份清单，四个业务接口均可取得。

扩大项目命令、委派、用量与执行保护后 463 通过、14 跳过。实测记录在本地 `output/r11b.xml`。

## HAR-R12

R11 的 31 项补测首次有一项并发使用同一份合成历史碰到进程锁。按实际恢复顺序串行复查后 31 项全部通过。独立审核在编辑期间遇到 6 项来源变动，稳定版本重跑通过。

12 个受信服务提供者分目录安装，沿用四个协议、两种循环、两种会话存储、工具表、摘要、预算与上下文实现。依赖解析后只加载选中的入口。提供者缺失、声明不符或作用域错误时拒绝相关操作。首个测试命令指定的目录不存在，改用 tests/ai 后 205 通过、9 跳过（本地 output/r12b.xml）。八组预设与工具提示对照无变化。重建并独立安装 wheel，隔离解释器发现 27 个候选，同时请求四种协议和默认服务，依赖展开 10 个，其中应用级 8 个。本阶段协议验证为离线。
