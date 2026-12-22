# 2026-12-22 工具子进程凭据隔离

在 codex/security-hardening 上从本地 main 的 7d8d66a 开始。对应 LOCAL-01.14 和 [FIX-045](../fix/README.md#fix-045)。另一个工作区中的 MCP 审批与缺陷修复未纳入。待审核，未提交。

[定向测试](../../tests/coding_agent/test_tool_environment.py)在隔离副本使用合成数据。基线五项失败，包括真实 Bash、hook 与审批绑定、损坏设置、grep 和 find 的环境传递。修正后五项通过。补充非法服务商引用与离线导出脱敏的组合测试，合计六项。

首次联合运行有 19 项失败，涉及长临时路径折行、回环端口和 macOS 嵌套沙箱限制。保留断言，用短临时路径、空 HOME 和本地回环权限复验，加入会话导出后 200 项通过、7 项跳过。最终在独立安全工作树复验 201 项通过、7 项跳过。覆盖工具环境、搜索、Bash、审批、权限、服务商、凭据、项目限制和会话导出。

运行环境为 macOS 和 Python 3.12。三个真实 API 用例及四个 Windows 或 WSL 用例跳过。未执行全量回归或真实模型调用。[过滤范围](../spec/tools.md#tool-environment)不覆盖文件读取、任意其他环境变量或受信插件自身的进程权限。

接续 Linux 专项和联合回归见[独立验收记录](log-20261222-linux-security.md)。
