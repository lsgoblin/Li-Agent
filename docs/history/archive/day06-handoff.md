# Day 6 交接 · write 待审核，下一步 Bash

交接快照日期为 2026-11-04（北京时间）。工作区是 `D:\test\coding-agent`，当前分支为 `main`。恢复工作时先读 [.AGENTS.md](../../../.AGENTS.md)，再核对 Git 状态。产品的只读参照是本地 `D:\test\Pi-Agent`，基准提交为 `335263283d0a91da6834f4b29b01fbeb0d2f87ad`。

## 已提交

Day 5 五个小步已完成验收并提交到本地。交接时 HEAD 为 `9d6df9f`。

| 提交 | 交付 |
| --- | --- |
| `937a214` | 多轮任务提交、会话保存和重开追问 |
| `0de1b81` | 统一运行事件与通知 |
| `9250c80` | CLI 实时正文和工具状态 |
| `e946e0d` | `chat` 持续输入、多行编辑和会话重开 |
| `9d6df9f` | Ctrl+C 停止当前轮次，等待资源清理后返回输入 |

Day 5 验收与取消行为详见 [Day 5 开发记录](day05-log.md)。

## 待审核 · Day 6 的 write

`write(path, content)` 已注册为默认工具。它检查解析后的工作区路径，自动创建缺失的父目录，按原文写入 UTF-8，允许空内容。已有文件通过同目录临时文件、刷盘和 `os.replace()` 整文件覆盖。替换失败时原文件保留，先创建的空父目录可能留下。write 和 edit 共用临时文件准备，取消时等待在途写入收尾。

- 实现位于 `src/coding_agent/core/tools/write.py`，核心替换调用在第 26 行。共用逻辑在 `src/coding_agent/core/disk.py`，默认注册在 `src/coding_agent/core/tools/registry.py`。
- 上次 Windows 离线回归执行 `uv run --extra dev pytest -q -k 'not live and not executes_real_task'`，264 passed，50 deselected。真实 API 验收 `tests/coding_agent/test_write.py::test_live_run_creates_module_with_write` 通过。测试核对了新模块完整内容、函数返回值及未决工具记录的落盘顺序。详见 [Day 6 开发记录](day06-log.md)。
- 交接时暂存区为空。write 的待审核范围包括上述实现、`edit.py` 和 `safety.py` 的关联改动、`tests/coding_agent/test_{write,app,tools}.py`，以及 README 对 write 的说明、架构、功能表、路线和 Day 6 开发记录。
- 旧的 README 参考段落、`docs/README.md` 导航改动、`day05-handoff.md` 和本交接文档属于独立范围。只在用户审核同意后提交对应改动。沿用本地提交和保留独立改动的协作规则。

## 接下来的工作

先确认用户是否已审核 write。确认后只提交 write 的范围，核对 README 中相关片段，再开始 [路线图](../../product/roadmap.md) 的 Bash 配置和输出编码小步，对应 [功能表](../../product/features.md) 的 TOOL-04 和 TOOL-06。

从 `src/coding_agent/config.py`、`src/coding_agent/core/tools/bash.py`、默认注册及 `tests/coding_agent/test_bash.py` 入手。当前执行器使用 `asyncio.create_subprocess_shell`，Windows 当前实际走 CMD。输出固定按 UTF-8 解码，并限制头尾长度。参考本地 Pi 的 `packages/coding-agent/docs/windows.md` 和 Bash 实现，先确定实际 Bash 路径、显式配置优先级、缺失时的提示，以及原生命令中文输出的解码策略。验收覆盖中文输出、超时和进程树取消，并检查原有命令审批与工作区初始目录的行为。

后续依次是基础系统提示、项目规则加载和 grep / find / ls。
