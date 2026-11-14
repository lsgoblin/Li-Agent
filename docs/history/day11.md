# Day 11 · Li-Agent 项目更名（2026-11-12）

用户明确要求项目改名为 Li-Agent 并提交，后续确认目录目标为 D:/test/Li-Agent。实施起点 main / 414db490f067e90d8150d1024b323ee912ea687e，暂存区为空；原有独立修改保留。

## 改名范围

- 产品名 Li-Agent，Python 发行包名 Li-Agent（安装规范化名称 li-agent），命令入口 li-agent。
- 更新项目元数据、uv.lock、CLI 帮助及当前 README/使用说明/产品文档中的名称和启动命令。
- Python 包 coding_agent、python -m coding_agent 入口、AGENT 环境变量、~/.coding-agent 用户规则与 .agent-sessions 会话位置及格式保持兼容；Pi 参考项目和历史记录的原名保留。
- 文件夹移动两次均被 Windows 拒绝，提示有进程占用。用户明确允许先完成项目中其余命名，因此本地目录仍为 D:/test/coding-agent，尚未改为 D:/test/Li-Agent；未结束用户进程或改动参考仓库。

## 验证与提交范围

uv.lock 的项目名称已同步，uv lock --check --offline 通过，依赖版本不变。首次离线重新解析因依赖缓存不全失败；原依赖锁同步名称后校验通过。无构建隔离的安装尝试因当前环境没有 setuptools 失败，随后常规 uv sync --locked --extra dev 成功构建并替换旧发行包，无需修改依赖。

uv run --locked li-agent --help 与 uv run --locked python -m coding_agent --help 均正常显示命令及新产品名。CLI、会话 CLI、配置离线回归 34 passed / 3 deselected；未请求真实模型 API，本次不宣称新增 Agent 行为验收。

仅暂存改名文件/hunk 并按用户明确指令提交，提交信息使用中文，不 push、不改写 414db49。既有 config.py 默认步数 40→80、旧文档/Notes/交接和 11-12 五项计划等独立内容不纳入本次提交。本次不实施既有五项产品计划，具体日任务沿用工作区台账 20261112-06；提交结果以 Git 记录为准。

## 11-13 Bash 01～04 局部交付（待审核，未提交）

用户授权完成 [20261113-01～04](../tasks/20261113-tasks.md)：公开 command/timeout 及历史审批读取兼容、Pi 有界增量累积/尾部截断、惰性单日志及异步管道合流本地 Shell 后端已接通。原请求参数/token 不改写，新省略超时不设默认；旧无契约标记的省略超时保留 60 秒。完整参数展开和有限重试保持；模型/审批路径共享 Bash execute，本轮未开发 06 工厂/注入或 07/08 完整事件展示。

最终离线 518 passed / 60 deselected，无真实 API 请求。真实 Windows Git Bash 覆盖延迟、合流、中文与空格路径、环境、退出码、长输出、超时/取消回归；独立完整日志 60014 原始字节与源输入一致，且执行中收到部分快照。旧 WSL -s/stdin 冒烟确认中文、目录映射和退出码；POSIX 仅构造，完整 WSL/POSIX 生命周期未验收。

失败和修复均保留：局部初次 75 passed/1 failed 为 Windows CRLF 预期遗漏；第一次全量 508 passed/3 failed 为旧 stderr 断言及进程预算环境污染，随后显式限定测试预算。第二次全量 500 passed/14 failed 暴露移除 Git cmd 发现后选中 WSL、Windows Python 路径失效，已恢复既有适配并加固定回归。慢回调追加检查 52 passed/1 failed 暴露退出宽限计时可能丢另一管道尾部，修复后纳入最终全量。自审发现 Python utf-8-sig 会吞掉不完整 BOM，改为普通增量 UTF-8 后单独消耗首 BOM，EOF 替换检查通过。中间通过轮次和全部失败原始报告保存在忽略目录 `evals/results/20261113/tasks01-04/`。

已同步说明书、事件字段、决定、路线图、功能描述和当日台账；01～04 待审核，05～10 未开始，不改父级完成统计。main/c55b588、暂存区为空，未提交/push；既有独立修改保留，Pi 只读。


## 11-13 现有真实 API 测试集执行

用户要求执行上轮未运行的 60 项。收集核查发现名称筛选并非 API 分类：60 项中 52 项依赖 api_config、8 项为本地检查；另有 1 项真实 CLI/API 被 -k not live 包含在前述 518 项中。因此撤回此前“纯离线 518、60 项真实 API、未请求 API”的表述，旧数字只保留为名称筛选结果。本轮执行原 60 项及补充 CLI，共 61 个唯一测试。

首轮 55 passed / 6 failed / 0 skipped。验收脚本将 basetemp 放在仓库忽略目录，意外继承项目 .AGENTS.md，导致固定预算压缩、规则重载和恢复规则列表 3 项失败；迁到仓库外新工作区复验 3 项全部通过。首轮失败与复验证据分别保留，不合并为首次全通过。按最新结果为 58 passed / 3 failed / 0 skipped；真实 API 依赖 51/53 通过，本地 7/8 通过。当前模型 DeepSeek-V4.1-Flash，未替换真实模型响应、未修改配置文件或断言。

剩余两项鉴权失败是当前服务对故意无效密钥返回 403/PermissionDeniedError，旧断言只接受 401/AuthenticationError；另一项本地不可达端点检查漏传必需 model，实际在请求前 TypeError。详细失败、每项结果和独立目录见忽略目录 `evals/results/20261113/live-api/REPORT.md` 与 summary.json；日志已检查凭据脱敏，所有测试新会话仅本地保留。用户要求的测试集执行已结束，09 整体仍进行中，05～08/10 未开始，不能据此宣称 Bash 全部对齐或平台验收完成。main/c55b588、暂存区为空，无提交/push。


## 11-13～14 Bash 剩余实现与验收接续（待审核，未提交）

按用户确认的 05～10 范围单 Agent 实施：Windows Job 拥有进程树，POSIX 组及退出信号收尾，父退出/EOF/100ms 空闲宽限分离，旧 WSL 用 WSL Python 3.12+ 监督器复用 POSIX 后端；末块静默更新、最终/取消快照和 close 失败取消传播；工厂/BashOptions 纯 hook/前缀及实际 command/cwd/shell/env 摘要/operations 审批绑定；最近 5 视觉行、独立日志警告/范围/耗时和 no-stream 完整入口。

新契约 3 强制绑定。兼容审查发现旧请求缺少环境基线，因此旧参数和 legacy_token 保留只读，不能用旧 token 执行新上下文；须重新核对当前详情使用当前 token。旧已完成审批按原哈希读取，未决工具仍不能重放。原生独立窗口人工视觉、独立 Linux/macOS 主机及强制内核 SIGKILL 不计已验。

本地先 532 passed，补充后 538 passed；最后一轮因应用退出测试在 PID 文件写入完成前终止进程而失败（1/538），修正等待完整 PID 后 539 passed/53 API deselected，真实注入工厂新增专项 1 passed。旧 WSL 实测断桥丢尾、移除 Job 仍失败，新增监督器后静默/连续/超时均通过且子进程不存活；最初冷启动上限太短未开始用户命令的超时记录保留。

API 中间轮 61 passed；新契约/旧待批迁移后最终轮 60 passed/1 failed，规则重载读到新值但模型附加解释，独立复验仍失败。09/10 提前写成全部待审核的汇总撤回，剩余接至 20261114-01/02。11-14 共享提示把通用汇报限定为未指定格式的开发任务，明确精确格式只返回指定内容，未硬编码答案或放宽断言，真实单项修正后通过，整轮复验单列记录。

另有 6 组真实 Bash（普通/批准/拒绝/取消审批/非零/运行中止）及 no-stream 真 CLI 原始日志字节、事件/未决保护检查通过；ConPTY 40/80 列 UI fixture 保存 ANSI/HTML，未冒充独立原生窗口人工验证。原始工作区、会话和失败记录均在忽略目录 evals/results/20261113/tasks05-10/、evals/results/20261114/，共享报告脱敏。完整映射见 [对齐报告](../reports/20261113-bash-alignment.md)，所有独立 hunk/Notes/旧交接/默认步数 80/重试保留，Pi 只读，main/c55b588，暂存区为空，无提交/push。


11-14 最终接续：提示词精确格式单项通过后，完成整轮本地 540 passed/53 API deselected、API 相关集 61 passed（53 API+8 本地），旧 60/1 及独立失败保留，未放宽断言。05～10 的实现、适用验证、文档和审核材料已交付；11-14 两项待审核，原日 09/10 保留顺延，不自动标记审核完成或全平台完全对齐。证据见忽略目录 evals/results/20261114/REPORT.md；main/c55b588、暂存区为空，无提交/push。

审核登记（2026-11-14）：用户已审核通过本次 Bash 对齐及精确格式修正交付，并授权中文 commit；仅认可实际交付和适用证据，未覆盖不变。独立改动保留，不 push，实际提交以 Git 记录为准。
