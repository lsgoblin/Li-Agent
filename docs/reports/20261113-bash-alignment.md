# 2026-11-13 Bash 对齐映射与交付审核

状态：01～08 实现及适用验证已有交付；09/10 于 11-14 完成剩余失败修正及本机适用验证/文档交付，待用户审核，最新结果见 [11-14 接续台账](../tasks/20261114-tasks.md)。未提交/push。不是已审核的“跨平台完全对齐”声明。需求依据为 [11-12 的 01-A～01-J](../tasks/20261112-tasks.md#20261112-01)，执行唯一入口为 [11-13 台账](../tasks/20261113-tasks.md)。参照 HEAD 335263283d0a91da6834f4b29b01fbeb0d2f87ad，Pi 仓库只读。

## 要求映射

| 需求 | 实现位置 | 日任务 | 验证与证据 | 当前结果/边界 |
| --- | --- | --- | --- | --- |
| 01-A 参数/超时 | [bash_input.py](../../src/coding_agent/core/tools/bash_input.py)、[bash.py](../../src/coding_agent/core/tools/bash.py)、[prompt.py](../../src/coding_agent/core/prompt.py) | 01 | test_bash_alignment 的非法/边界/透传检查；test_bash_remaining 的工厂调用 | command/timeout；小数/有限正数/最大值，缺省无超时；历史入口独立校验 |
| 01-B 工厂与职责 | [bash_options.py](../../src/coding_agent/core/tools/bash_options.py)、[registry.py](../../src/coding_agent/core/tools/registry.py)、bash.create_bash_tool、local_bash.create_local_bash_operations | 04/06 | test_factory_prefix_hook_and_forbidden_backend、test_actual_context_token_invalidates_and_import_replays | 普通/批准后共用 execute；只支持应用注入，无 SSH/容器框架 |
| 01-C Shell/管道 | [local_bash.py](../../src/coding_agent/core/tools/local_bash.py)、[wsl_supervisor.py](../../src/coding_agent/core/tools/wsl_supervisor.py) | 04/05 | test_bash.py、test_bash_alignment.py、test_legacy_wsl_supervisor_keeps_continuous_tail；legacy-wsl.json | Windows Git Bash、Linux/WSL 真实执行；argv/旧 WSL stdin；接收顺序合流 |
| 01-D 累积/有界内存 | [output_accumulator.py](../../src/coding_agent/core/tools/output_accumulator.py) | 02 | 跨块 UTF-8/emoji、BOM/非法/未完成字节、滚动半行与内存检查 | 原始/解码字节、行、末行字节独立累计，finish 幂等 |
| 01-E 尾部/元数据 | output_accumulator.truncate_tail、bash.execute、[render.py](../../src/coding_agent/cli/render.py) | 02/07/08 | 1999/2000/2001 行、51199/51200/51201 字节，超长末行；40/80 列 | 模型正文给可见范围/部分末行和完整路径；元数据 snake_case，UI 预览独立 |
| 01-F 惰性原始日志 | output_accumulator 的 persist/write/close，bash 的收尾 | 03/07 | 创建/write/flush/close 故障；process-log-evidence.json 与 focused-api.json 的完整字节核对 | 短输出无文件，长输出单日志，关闭后保留；用户手动清理，无配额 |
| 01-G 更新/展示 | bash 的 dirty/mutex/publisher，[transcript.py](../../src/coding_agent/cli/transcript.py)、render.bash_output、[main.py](../../src/coding_agent/cli/main.py) | 07/08 | trailing_update；40/80 列与完整参数；ConPTY 渲染，NO_COLOR/no-stream 真 CLI；focused-api 事件序号 | 末块静默仍发布；最终/取消快照；最近 5 个视觉行；日志警告独立；原生窗口人工视觉未验 |
| 01-H 生命周期 | local_bash 的 wait_output/_kill_tree、[windows_job.py](../../src/coding_agent/core/tools/windows_job.py)、wsl_supervisor | 05 | 真实静默/连续后代、parent-exit timeout、启动/运行取消、Windows owner termination；Linux SIGTERM；legacy-wsl | 100ms 空闲宽限随数据重置；Windows Job/进程组；取消仍上抛；清理失败报告不确定性 |
| 01-I 审批/兼容 | [approval.py](../../src/coding_agent/core/approval.py)、[session.py](../../src/coding_agent/core/session.py)、[app.py](../../src/coding_agent/app.py)、[context.py](../../src/coding_agent/core/context.py) | 01/06/07 | 原审批锁/保存失败/取消回归；环境变化失效、前缀引入 ASK、导入导出；focused-api approve/reject/cancel | 原始请求不改；上下文 command/cwd/shell/env 摘要及 operations 身份绑定，落盘后才执行；旧绑定兼容见说明书 |
| 01-J 联验/证据 | [test_bash_remaining.py](../../tests/coding_agent/test_bash_remaining.py) 及现有回归、真实 API 集 | 09/10 | 中间回归 538 passed/53 deselected；API 中间轮 61 passed（53 API+8 本地），最终 11-13 轮 60/1，见下方接续；6 组 Bash 专用真实联验；本地报告 | 成功/失败/修复均保留；53 项按 fixture 分类，不能把名称含 live 当 API 分类；用户审核未完成 |

## 证据位置与失败保留

证据均在本地 Git 忽略目录 `evals/results/20261113/tasks05-10/`，不进入提交：

- offline.txt：539 passed / 53 deselected；按 api_config fixture 排除全部真实 API，不再按名称筛选。首轮 offline-first.txt 为 532 passed；offline-pid-handshake-failed.txt 的 1 failed/538 passed 为 PID 文件尚未写完就终止应用，已改为等完整 PID；修复后 539 项通过。随后新增真实注入工厂专项 1 项通过。最新提示词修正后的回归在 evals/results/20261114/。
- api-regression/pytest.txt、progress.json：61 项全通过，含真实 API 依赖 53 项及原 live 名称筛选中的 8 项本地检查，244.76 秒；真实响应原样转发，不构造模型流认定能力。
- focused-api.json：普通、ASK 后批准、拒绝、取消审批、非零退出、运行中中止 6 组全通过。各组独立工作区/会话及事件数可追踪，长日志源字节一致，取消后保留 interrupted_tools，未批无副作用。
- nostream.json/stdout/stderr：真实 CLI --no-stream --verbose-tools、NO_COLOR、40 列，完整日志 60008 字节独立比对；无实时 tool_update。
- render-40/80.ansi、expanded.ansi、html：本机 ConPTY 执行 UI fixture，stdin/stdout 均 isatty=true；文件按 40/80 列单独生成并核对；不是独立原生窗口人工视觉证据。
- posix_probe.py：在 WSL 的真实 Linux Python 执行本项目 POSIX 后端，静默/连续后代、超时和 SIGTERM 应用退出通过。legacy-wsl.json：Windows 旧 WSL -s/stdin 下三组子进程均未存活，连续输出含最后一片，超时状态正确。

首次旧 WSL 父退出丢尾可复现，去掉 Windows Job 仍存在（legacy-wsl-nojob.json）；不是把该失败当已通过。新增 WSL 内 Python 监督后复验通过。初始用 0.3/3 秒上限时监督器尚未启动用户命令即超时；随后给予本机 WSL 冷启动适当上限，再分别检查正常/超时。原失败和启动边界保留。旧 API 集的 55/6、独立目录复验后的 58/3 记录保留于 live-api/，本轮修复断言/漏参后 61 项通过，未删除失败。

## 适配与未覆盖

- Windows 非 Program Files Git 安装仍通过 PATH 的 Git cmd 定位 bin，优先于旧 WSL；保留已有 Python UTF-8 环境设置。Windows Job Object 拥有进程树，关闭/应用终止杀掉后代，清理失败不报假确定。
- 旧 WSL 仍使用 -s/stdin，但在 WSL 内复用 POSIX 后端做进程监督，以免启动器在 Linux 父退出时提前断桥。需要 WSL 内 Python 3.12+、wslpath 及可访问的应用安装目录；缺少时明确失败，可选 Git Bash。WSL 环境传递遵循 WSLENV（已验证显式变量及中文/空格 cwd）。监督器只传输原命令，不加载 Pi 配置，不改写用户命令。
- spawn_hook 只接受应用显式声明的同步、无副作用解析函数。这个纯度是可信应用代码的契约，不能靠 Python 自动验证任意函数无副作用；模型不能提供 hook 或其他执行配置。env 原值不写入审批日志，只绑定摘要并显示脱敏差异；显式删除项可见。
- 新请求输入契约 3 强制 execution_binding；当前读取器兼容旧记录。旧 0～2 待批原参数及 legacy_token 只读保留，不执行旧 token；必须重新核对当前实际上下文并使用当前 token。旧已完成记录仍按原哈希读取。旧读取器可能拒绝新记录，不能用旧读取器重放新请求。显式 timeout_sec 及旧省略 60 秒仅历史审批兼容，新请求省略无超时。
- 已验证 Windows Git Bash、Windows 旧 WSL 和 WSL 内 Linux POSIX 分支；未在独立 Linux/macOS 主机上复验。独立原生终端窗口人工视觉、强制内核 SIGKILL 后的 POSIX 外部副作用不作为已验范围。ConPTY 与原生窗口证据分开，不把测试数量换算产品完成率。

实现、适用验证、用户审核、Git 状态分别记录；用户尚未审核本次交付，不提升父级功能完成统计。main/c55b588，暂存区为空，保留全部既有独立 hunk，无 commit/push。


## 11-14 接续与结果口径

11-13 最终 API 轮 api-final/ 为 60 passed/1 failed，独立 api-rule-rerun/ 再次失败：系统规则确已更新，模型也读到 OAK-372，但附加解释，未满足精确输出断言。不能用前面的 61 passed 覆盖这两次失败。11-14 将通用汇报要求限定在未规定格式的开发任务，明确精确格式只返回指定内容；没有解析或硬编码测试答案，没有放宽断言。真实单项 prompt-fix/ 已通过，整轮复验结果在 11-14 台账持续更新。模型格式服从是实测结果，不保证未来请求确定一致。


最终接续结果（2026-11-14）：提示词修正后的严格单项通过；最终本地 540 passed/53 API deselected，API 相关整轮 61 passed（53 API+8 本地重叠）。证据在 evals/results/20261114/REPORT.md、local/、api-final/、prompt-fix/。11-13 最终 60/1 及独立失败保留，不当作首次通过。实现与本机适用证据已交付、待审核，独立原生窗口等未覆盖保持，父级状态与完成统计不自动提高。

审核登记（2026-11-14）：用户已审核通过本次 Bash 对齐及精确格式修正交付，并授权中文 commit；仅认可实际交付和适用证据，未覆盖不变。独立改动保留，不 push，实际提交以 Git 记录为准。

审核与 Git 收尾（2026-11-14）：用户已审核通过，源码提交 `668f1d3` 已实际生成，未 push。本轮提交剥离独立重试/默认步数调整等内容，暂存导出树验证 534 passed/53 API deselected，加显式源码路径 2 项检查通过；原工作区完整验证 540/61 记录保留，两种范围分开，不冒充同一提交测试数。未覆盖不变。
