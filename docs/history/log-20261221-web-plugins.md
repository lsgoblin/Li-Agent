# 2026-12-21 网页插件开发与隔离验收

分支 `codex/web-browser-plugins`，起点 `4a21ddf`。对应本地台账（20261221-17～48）与[路线图](../product/roadmap.md#web-tasks)。开工时 Web 草稿首项与既有 16 重号，仅顺延 Web 草稿，保留此前提交记录。未提交、未推送，待审核。

## 实现与证据

- WEB-01～04 在宿主核对每个插件的项目授权、允许域名、开发来源和 DNS，限制请求、时间与正文预算。可选工具按最终注册表组装风险提示。沿用终端工具事件、耗时和历史。参见[契约](../spec/web.md)及[独立开关与缺包测试](../../tests/coding_agent/web/test_runtime.py)。
- WF-01～08 完成单跳传输、重定向、HTML 正文、Markdown、明文、限长、重试、轮次缓存和可选 PDF 子进程。[抓取测试](../../tests/coding_agent/web/test_fetch.py)首轮 5 项通过，追加 localhost 固定地址、缓存过期与本地不受信 TLS 证书拒绝。
- WS-01～08 统一三个后端，支持多词、限并发、稳定排序、来源编号和独立密钥。按 [DDGS 选择逻辑](https://github.com/deedy5/ddgs/blob/main/ddgs/ddgs.py)和[引擎源码](https://github.com/deedy5/ddgs/blob/main/ddgs/engines/duckduckgo.py)核对请求目标。用宿主直连固定 HTML 端点，避免多引擎自动选择。[搜索测试](../../tests/coding_agent/web/test_search.py)与 plugin_runtime、harness 联跑 193 项通过。限流响应与凭据均为模拟。
- BR-01～12 在独立 Chromium 上下文验证表单、滚动、导航、引用、跨端口拦截、诊断、标签页和取消释放。[浏览器测试](../../tests/coding_agent/web/test_browser.py)共 6 项通过。Attach 使用空临时配置目录与独立进程，断开后原始测试页仍存在。有头路径只核验启动参数和重启，未实际打开有头窗口。
- [三工具联合用例](../../tests/coding_agent/web/test_browser.py)调用 app.run_task，用模拟模型流驱动本地 POST 搜索端点、HTTP 文章和真实 Chromium。断言注入样本留在 tool 消息，PNG 经现有视觉附件进请求和会话，工具结束事件不含图片，篡改调用归属被拒绝。该测试验证接线和状态，不评价模型行为。

## 失败与复验

1. [FIX-033](../fix/README.md#fix-033) 初次同源 302 未到达目的页。导航跳转换成重新受控的 GET，子资源逐跳限制同源。追加两跳用例时发现被拒绝的第二跳会显示 Chromium 错误页并报成功。补充失败识别后重跑浏览器测试，合法目标可达，越权目标零命中。
2. 首轮全量 1499 通过、78 跳过、21 失败。包含临时目录换行、缺少两份冻结评测样本、隔离 PATH 缺 rg、既有剪贴板失败及 [FIX-034](../fix/README.md#fix-034) 两个退出异常。补回测试所需只读样本和 rg 路径，轮次退出兼容普通注册表。并行中断、权限、配置及评测回归 106 项通过，审批菜单 7 项通过。
3. 第二、三、四次全量各 1526 通过、76 跳过、2 失败。除剪贴板外，另一失败依次为插件路径、脱敏文字、Hook 诊断因列宽或临时路径换行而被拆开。没有修改这些断言。180 列下同组 110 通过、2 跳过。
4. [FIX-023](../fix/README.md#fix-023) 的剪贴板空图断言在 git archive 导出的未改动 4a21ddf 上独立复现，macOS 先返回仅支持 Windows 的平台提示。

## 验收环境

macOS ARM64，Python 3.12.16，uv 冻结依赖，Playwright 1.66.1 与 Chromium 161。使用不带 .env、个人配置或现场会话的临时源码副本，清空继承环境，设置临时 HOME 与短测试目录。仅复制回归需要的 fixtures 及冻结测量数据。使用已有的 Chromium 可执行文件，用户浏览器及个人资料未接入。

- 安装全部可选依赖后，`python -m pytest -q tests/coding_agent/web` 共 20 项通过。单装 dev 的副本运行 Web 与 plugin_runtime，152 项通过、3 个可选模块跳过。
- 未发真实模型请求或真实搜索查询。外部资料核对与依赖下载不计在线产品验收。未核验实际限流额度、外部 HTTPS 网站兼容性、付费服务、真实模型视觉和注入抵抗、Windows 或有头窗口。
- 最终在同一隔离副本设置 COLUMNS=180，执行完整 pytest。1527 通过、76 跳过、1 失败（FIX-023）。只统计本专项运行，独立视觉验收见当日台账 49。未修改既有回归断言。
- uv lock --check --offline、32 个任务编号与锚点、手册 JSON、新文档相对链接、本专项差异空白检查通过。全工作树 git diff --check 仍提示原有 .gitignore 第 17 行末尾空行，按要求保留。

## 用户要求的自审与复验

本地记录（20261221-50） 在 codex/web-browser-plugins 的 1a594ae 工作树进行，保留独立的视觉验收记录。新建隔离副本，离线按 uv.lock 安装依赖，清空继承环境，不含项目 .env，使用临时 HOME、测试站、合成凭据和临时 Chromium。原有 20 项专项全部复现通过。按 32 项核对实现后，扩充边界检查。

| 复核范围 | 首次结果与处置 | 复验证据 |
| --- | --- | --- |
| WEB-01～04 | 复核插件选择、网络授权、域名和开发源、提示和事件。预算用尽会阻止释放浏览器，见 [FIX-038](../fix/README.md#fix-038) | [运行时](../../tests/coding_agent/web/test_runtime.py)和三工具联验。仅 stop 不消耗额度，重启不能重置预算 |
| WF-01～08 | [FIX-037](../fix/README.md#fix-037) 重复响应头丢失 no-store。[FIX-041](../fix/README.md#fix-041) 嵌套隐藏节点在两种输出格式下均报错 | [抓取测试](../../tests/coding_agent/web/test_fetch.py)验证合并缓存指令及先处理子节点。其他用例复验授权、文本、链接、重试、缓存、PDF 和 TLS 拒绝 |
| WS-01～08 | [FIX-035](../fix/README.md#fix-035) 旧模型密钥误用和 JSON 转义回显，[FIX-036](../fix/README.md#fix-036) 引用网址被截断 | [搜索测试](../../tests/coding_agent/web/test_search.py)检查旧凭据冲突零请求、解码后脱敏、引用完整性与 URL 去重边界。复验模拟后端、并发和限流 |
| BR-01～12 | [FIX-039](../fix/README.md#fix-039) 连接失败丢失原标签，[FIX-040](../fix/README.md#fix-040) 被拒绝的 POST 导航与下一次打开冲突 | [浏览器测试](../../tests/coding_agent/web/test_browser.py)检查无效地址及模拟连接失败保留原上下文、未授权 POST 零命中、紧接着的 GET 和旧引用拒绝。复验截图、取消、窗口参数、诊断和临时实例 Attach |

首次新增 6 项定向用例均失败，修复后 26 项通过。继续补测嵌套正文、排序与模拟连接故障，新增 4 项中首次 2 项通过、2 项失败。修复正文提取后，Web 专项 30 项通过。核对源码及测试与隔离副本一致、32 项任务映射、缺陷证据链接、手册示例 JSON、离线锁文件和本次改动空白检查。

全量复验 1537 通过、76 跳过、1 失败，唯一失败是已在开发起点复现的 [macOS 剪贴板断言 FIX-023](../fix/README.md#fix-023)。仅 dev 依赖运行 Web 和 Plugin Runtime，152 通过、3 个可选模块跳过。自审在上述隔离范围内未发现剩余阻断项。未调用真实模型、付费搜索或公网搜索，未验证有头窗口、Windows 和真实搜索兼容性。此记录仅代表自审，未作独立审核或用户签收。未提交、未推送。

## 收尾复核

本地记录（20261221-51） 在 1a594ae 工作树的临时源码副本中，使用锁定的全套可选依赖、空白 HOME、回环 HTTP 站点和独立无头 Chromium。初次沙箱禁止绑定端口，获准后 Web、Harness、Plugin Runtime 联跑 220 项通过。新增两项首次均失败。修正 [FIX-042](../fix/README.md#fix-042) 无正文的长度预检和 [FIX-043](../fix/README.md#fix-043) 导航超时清理，验证后续 GET 仍受预算限制、超时后可以重新打开文章。联跑 222 项通过（含 Web 32 项）。未调用公网搜索或真实模型，未实测 Windows 或有头显示。未提交。

## 2026-12-22 独立复核与提交

网页抓取和搜索提交为 `fba14a7`，隔离浏览器与截图提交为 `85b6527`。拆分后的两份源码分别联跑 Web、Harness 和 Plugin Runtime，209 项及 222 项通过。未推送。
