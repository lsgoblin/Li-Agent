# 第三阶段最小宿主规划核验

2027-01-01 · `codex/refactor-harness` · 规划基线 `d75862f` · Python 3.12.16

[设计提案](../design/minimal-host.md) · [路线图 4.14](../product/roadmap.md#minimal-host) · [决策 D40](../design/decisions.md#d40) · [第二阶段验收](../reports/20270101-plugin-acceptance.md)

用户指定 `coding_agent/` 顶层只留五个目录与两个入口文件。本次交付为文档和基线核验。现有程序、依赖、打包和配置均未变更。HAR-R16～R23 的实施验收另记。

## 实际结构

`git ls-tree --name-only d75862f:src/coding_agent` 返回 9 个目录和 7 个文件。其中保留 6 项，新增 `host/`，拆分或迁出 10 项。工作树中额外可见的 `features/`、`tools/`、`__pycache__/` 不在该 Git 树内。插件目录中的 `plugins/tools/` 属于工具注册表服务，需要保留。

按 Git 跟踪的 Python 文件解析绝对和相对导入，含函数内部语句。以导入方与目标模块配对去重，仅统计能对应到 `src` 文件的直接引用。`plugin_runtime` 到 `builtin`、`core` 分别有 8、18 对。`plugins` 到 `app`、`cli`、`harness`、`core` 分别有 2、5、5、63 对。静态结果不含子进程命令和运行时加载，不能当作完整依赖清单。

| 实际依赖 | 迁移时要复验的行为 |
| --- | --- |
| `plugins/knowledge/commands.py` 读取应用私有函数，`plugins/entry/rpc/rpc.py` 导入应用和显示模块 | 私有发送复核、启动事件、提交流程和展示脱敏 |
| `composition.py` 从自身父目录找组合，`plugin_runtime/manifest.py` 从其上一级找安装根 | 跨目录移动后仍只使用同一安装下的官方清单和组合 |
| `test_package_removal.py`、`test_frontends.py`、`test_installed_services.py` 通过 `coding_agent.__file__` 定位安装 | 实删后从指定环境加载，不能回落到开发机的另一份副本 |
| `core/shell/local_bash.py` 的 WSL 启动字符串引用旧监督模块，插件隔离进程和 PDF 提取进程按相邻脚本定位 | 实际启动路径、取消和清理按平台分别记录 |

## 包发现探针

使用标准库 `PathFinder.find_spec`，显式指定搜索路径。在临时目录创建两个没有根初始化文件的空 `coding_agent` 目录，再与现有 `src` 做对照。仅解析模块位置，未运行新包或插件代码。

| 搜索位置 | 实测结果 |
| --- | --- |
| 一个空目录根 | `spec.origin` 为空，创建的命名空间模块没有可用的 `__file__` |
| 两个空目录根 | `submodule_search_locations` 包含两个位置 |
| 空目录根在前，当前 `src` 在后 | 解析至当前 `src/coding_agent/__init__.py` |

上述结果说明严格七项需要单独验证混合安装。未证明打包、同源校验或安全升级已可用。

## 现有程序离线检查

使用重构工作树的虚拟环境，隔离 HOME、USERPROFILE、TMPDIR 与 pytest 临时目录，清空继承的连接配置，设置 `COLUMNS=200`。以下 8 个文件合计 **82 通过，0 失败，0 跳过**。未发出模型请求。

```bash
.venv/bin/python -B -m pytest -q -p no:cacheprovider -k 'not live' --tb=short \
  tests/architecture/test_dependencies.py \
  tests/coding_agent/test_cli_release.py \
  tests/coding_agent/test_sdk.py \
  tests/coding_agent/harness/test_package_removal.py \
  tests/coding_agent/harness/test_installed_services.py \
  tests/coding_agent/harness/test_frontends.py \
  tests/coding_agent/harness/test_bundles.py \
  tests/coding_agent/plugin_runtime/test_official_integrity.py
```

未迁移源码，未切换包格式，未清除开发工作树的缓存，未构建新发行包。第三阶段的完整回归、平台检查、真实请求、性能与回退均未执行。


## HAR-R16 应用边界对照

`dfa54b0` 与 `d75862f` 的源码、测试相同。按 AST 解析跟踪文件中的函数内和相对导入，按调用文件去重。以下为源码 / 测试的文件数，迁移归属见[拆分表](../design/minimal-host.md#migration)。

| 原入口 | 源码 / 测试 | 另有调用 |
| --- | --- | --- |
| app | 6 / 94 | evals 1 |
| config | 37 / 102 | evals 1 |
| composition | 1 / 1 | 随包数据 |
| profile | 6 / 7 | SDK 导出 |
| builtin | 44 / 13 | 动态加载 official |
| harness | 19 / 63 | 子任务 |
| core | 98 / 153 | evals 2，含监督进程路径 |
| cli | 17 / 85 | scripts 1，控制台与 RPC 转发 |
| prompts | 3 / 3 | 同一轮预览和发送 |
| 根版本 | 1 / 1 | 构建属性 |

`uv build --offline` 从代码对照的独立副本构建，wheel 含 255 个 Python 文件、37 个 TOML。架构与入口、旧任务键及审计回放、SDK、组合、服务、前端、插件移除与完整性测试 90 通过。动态入口用全新进程验证惰性导入和 RPC 身份，子进程脚本存在性与实际运行分开。`scripts/benchmark_host.py` 用八组固定配置输出逐字段摘要。CPython 3.12.16、当前锁文件、隔离用户目录、关闭字节码写入。独立进程帮助 12 次中位数 445.31 ms，六个进程各预览五次中位数 5.32 ms。原始对照在本地 `output/minimal/base.json`。交替复测及真实首响应另记。


## HAR-R17 来源与入口

在 `d75862f` 副本先试根命名空间、可编辑安装和 sdist 重建 wheel。独立环境用 `uv sync --offline --locked --all-extras --no-install-project` 准备依赖。由 `uv export` 直接转离线安装未命中索引缓存。试验环境的源码、可编辑与 wheel 入口核对后，在重构树先迁出版本，统一模块与控制台入口，保留普通根直到 R22。框架与组合共用安装位置。导入前按文件定位父包、入口和同目录模块，拒绝混合预载、路径更换、同名包遮蔽。旧普通包优先的问题另用仓外启动前检查，不依赖新包先执行。

第一次针对性复验 84 通过、1 失败，发现回放读取预算字段会拉入安装逻辑。抽出历史字段定义后，架构、干净解释器中的混装探针、完整性、安装服务、组合、前端、移除、SDK 及版本测试共 99 通过。实际七项和所有仓内调用迁移仍需独立验证。


## HAR-R18 框架、授权与知识库

补记 R17 原型，三层试验包 257 个 Python 和 37 个 TOML 文件逐字节核对。首轮漏拷底层包，78 通过 10 失败，修正副本后 editable 和 wheel 各 88 通过。

服务类型、安装目录、组合、命令归属校验、注册批次与撤销归框架。框架不静态依赖宿主，项目授信、保留名、调用权限与受限存储由宿主核验。问答直接使用宿主绑定和请求接口，确认摘要同时绑定问题和片段。模型调用前仍检查实时来源，主对话不写入该请求。知识库与架构专项 35 通过。扩展、服务和兼容大组 502 通过、3 失败、1 跳过、3 排除，包含旧测试私有入口和运行中更改搜索插件触发的两项来源拒绝。另一组独立工具加载首轮 72 通过 1 失败。拆开启动设置、工具传输值与框架后 129 通过、13 跳过。修正测试调用后重跑全部失败项及相关边界 103 通过、3 排除。全仓另验。


## HAR-R19 执行与会话

`host.runtime` 处理提交和继续，`approvals` 在锁内核对执行绑定、发出决定、保存结果，然后交回同一执行函数。`lifecycle` 绑定轮次资源，`runner` 核对实际请求、工具批次与检查点，`session` 持有历史、锁、检查点与持久管理。临时存储实现跟随内存插件。会话回放只读取历史所需字段，输入展示解析不再读取工作区。两种传输复用同一适配器绑定。

审批、会话、SDK、权限、MCP、计量、替代循环、资源持有与取消等专项 369 通过、8 跳过、9 排除，包含 [FIX-192](../fix/README.md#fix-192) 的故障注入。该用例首次单跑失败，在借用复核之前即登记工具释放后通过。重构与取消修复分别提交。


## HAR-R20 · 业务与服务实现回到发布包

宿主保留发送视图、预算核验、历史身份、工具执行权限和组任务锁。摘要策略、预算策略、技能解析、组展示及提示贡献分归各插件。终端帮助由四份清单提供，执行仍检查当前选择与授权。新旧工具入口过渡期并测。独立副本实删 33 个包并逐个装回调用通过，另以缺少 Shell 的子进程验证懒加载和读取。修正测试中摘要类的旧引用后，相关 74 项通过。


复核发现 [FIX-193](../fix/README.md#fix-193)，保留原有工厂和包装回调协议。旧工厂可预览，分支操作只在需要时按安装、组合和禁用条件解析。原有 94 项与新增回归通过。


## HAR-R21 · 命令选择与前端分离

宿主负责参数、入口许可、退出码和共享输出。普通终端与全屏复核来源后加载共用会话，RPC 保留两种传输的惰性复核。三层副本用隔离解释器，显式提供单份应用与第三方依赖。评测、流回放和子进程均改用新入口。[SDK 迁移说明](../spec/sdk.md)列明不兼容导入和替代操作。

CLI、会话、实际 PDF 取消回收、隔离 Python 启动监督脚本等 270 项通过，4 跳过。首次架构检查未纳入前端共享父包，修正后含架构 80 项通过。另 RPC、SDK、评测与缺包等 71 项通过。POSIX 脚本试验不计入 Windows WSL 桥接实测。


## HAR-R22 · 切换七项发布结构

R17 与 R21 均复核通过后，删除转发文件、旧工具入口和根初始化。仅应用根使用隐式命名空间，SDK 和 CLI 先检查该根是否唯一。安装探针单独检查旧普通包优先的情形。离线同步后，两个入口与构建元数据均为 `0.1.0b1`。架构、来源、实删、服务、前端与 SDK 等 84 项通过。独立导出重建，两种归档均有 33 份插件清单，顶层与 Git 树一致。移出的本地缓存未纳入 Git。


## HAR-R23 · 回归与发布核验

正式验收以 `784685e` 的源码树 `1bc07b4` 为准。干净安装各 104 项通过，换装、实删重建 33 包、装回调用、九份保护样本与真实回退通过。新包真实用例 20 项通过。外层安全断言另有失败，防护阻止平台探测子进程继承凭据，禁网复现和预加载复查分开记录。

首次全仓 2299 项通过、2 项失败、115 项跳过。失败位于测试对旧异常名和模型流注入路径的引用，更正后原两个文件 21 项通过。新增 `scripts/check_distribution.py` 直接比较 Git、sdist、wheel 顶层类型和文件内容，正例通过，额外根文件、空目录、缺包文件和内容变化均拒绝。
