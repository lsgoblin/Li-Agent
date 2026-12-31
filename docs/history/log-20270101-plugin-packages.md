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
