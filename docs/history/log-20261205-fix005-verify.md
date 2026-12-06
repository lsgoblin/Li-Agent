# 2026-12-05 FIX-005 `diagnose` 恢复指引复验

承接 `docs/fix/README.md` FIX-005（2026-11-23 发现）。历史修复见 [上下文用例排查与溢出恢复](log-20261127-context-recovery.md)，其中 2026-11-28 审核返修已处理短结果、自定义会话目录与 PowerShell 引号转义。本轮在精确主线复核三类场景并销项，不重做已实现能力。

## 基线

- 主线 `main` = `origin/main` = `787b236667d64716e129df8c6534374ee659d27d`，tree `53f424b999d026e5d0d231ed9ba251c9481c0443`，工作区干净。
- 独立副本 `D:/temp/opencode/dec05-fix005-20261205`，分支 `ao/dec05-fix005`，HEAD/tree 与基线一致、干净。

## 现状核对（源码是否需要改）

- `can_try_resume`（`core/session.py`）在 `context_overflow` 下为假，诊断不再提示“可尝试 resume”。
- `can_recover_context`（`core/session.py`）要求 v2、`context_overflow`、有效工作区且 `shorten_latest_tool_results(messages)` 非空；短结果或超预算来自调用参数时不提示 `--recover-context`。
- `render_diagnostics`（`cli/render.py`）在可恢复时输出 `li-agent resume <sid> --recover-context [--sessions-dir '<转义目录>']`；Windows 目录按 PowerShell `EscapeSingleQuotedStringContent` 字符集合（U+0027、U+2018～U+201B）成对转义。
- 结论：**源码无需改动**；本轮仅复核并收口文档。

## 本地 CLI 复验

真实子进程 CLI（`python -m coding_agent`）+ 真实 PowerShell，合成 `context_overflow` 会话，不请求外部模型：

- 长结果 + 绝对目录：`diagnose` 退出 0，给出 `--recover-context`，不含“可尝试 resume”，不含连接错误。
- 相对目录：从父目录用相对名调用，生成命令使用解析后的绝对目录。
- 生成的命令经真实 PowerShell 打开同一会话：目录名含空格、普通单引号、弯引号 U+2018/U+2019、美元符号；低预算在请求前仍溢出（“仍超出输入预算”），证明已加载原会话且零模型调用，未出现“会话不存在”。
- 短结果：诊断不含 `--recover-context`，输出“当前没有可缩减的工具结果正文”。
- 错误返回：缺失目录与缺失会话均退出 2，且不给恢复命令。
- 脱敏：API key 与含密钥的会话名不出现在诊断输出；诊断不展开 10 KB 结果正文。
- 探针 19 项全部通过（`D:/temp/li-fix005-20261205-evidence/probe_fix005.py`，输出见 `probe_fix005.txt`）。

## 独立复验

coding-agent-17 在精确主线独立复验 **PASS**（`D:/temp/li-independent-dec05-06-fix005-verify/evidence/SUMMARY.md`）：真实 CLI 四场景；定向 `test_diagnostics.py` + `test_resume_app.py` **43 通过 / 1 跳过**；特殊字符实际运行覆盖 ASCII 单引号、空格、中文，弯引号由既有契约测试覆盖。

## 验证

- 定向：`uv run --extra dev pytest -q tests/coding_agent/test_diagnostics.py tests/coding_agent/test_resume_app.py` **43 通过 / 1 跳过**。
- 完整离线全量：`uv run --extra dev pytest -q` **906 通过 / 59 跳过**，与基线一致，无回归。
- 证据目录 `D:/temp/li-fix005-20261205-evidence/`：探针、输出与全量日志；补丁字节、SHA-256 与回放 tree 登记在当天台账 `20261205-06`。

## 未覆盖 / 限制

- 未发真实外部模型请求；沿用配置预算 + 短工具结果与合成会话的既有口径。
- 真实 Windows 终端人工视觉未重做；引号行为以真实 PowerShell 子进程与既有契约测试为准。
- 未显式指定 `--sessions-dir` 时的路径行为不在 FIX-005 关注点内。
- 不纳入真实视觉/新提供商、网关确切窗口、真实 OAuth/账单、外部包仓、公网部署、最终公开测评。

## 提交状态

- 仅独立副本内文档变更，未提交、未合并、未推送、无 PR；主 `main` 与远端保持 `787b236` 不变。
- FIX-005 收口为“已修”；待独立审核文档收口补丁。
