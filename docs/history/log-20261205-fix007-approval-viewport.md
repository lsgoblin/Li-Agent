# 2026-12-05 FIX-007 审批视口与长参数

承接 `docs/fix/README.md` FIX-007（2026-11-11 发现，登记 20261111-13/14）。历史已把审批反馈写入 Transcript（11-11-13），并让工具块展开显示完整参数（11-12-02）；本轮在精确主线复现剩余视口问题，做最小返修。

## 基线

- 主线 `main` = `origin/main` = `787b236667d64716e129df8c6534374ee659d27d`，tree `53f424b999d026e5d0d231ed9ba251c9481c0443`，工作区干净。
- 独立副本 `D:/temp/opencode/dec05-batch-20261205`，分支 `ao/dec05-batch`，HEAD/tree 与基线一致。

## 复现

- 合成安全 ASK：`printf approved > approved.txt # rm` 加 40 个参数与首尾标记，构造已暂停会话并读取 `approval_details`，不请求模型、不执行命令。
- 旧 `approval_text` 为 `json.dumps(indent=2)`，同一命令在 `arguments`、`execution_arguments`、`execution_binding` 中重复三遍；80 列下 23 逻辑行 / **36 显示行**。
- 80×24 的 chat 消息区高度为 `rows - 8 = 16`，只显示尾部 16 行：命令头、`workspace`、`execution_binding` 均不可见，仅尾部 env 与 `approval_token` 可见。首次输入批准短语后重绘仍贴底，关键信息在视口外。
- 工具块长参数：折叠保留头尾并标“省略”，Ctrl+O 展开后中段（`arg19`/`arg20`）可读，说明 11-12-02 的展开修复仍然有效。

## 实现

- `src/coding_agent/cli/render.py` `approval_text`：改为紧凑、按核对顺序排列，命令只显示一次；`execution_arguments`/`execution_binding.command` 与命令不同才单独显示，相同标“同上”；保留工作区、Shell、max_steps、timeout、完整执行绑定、脱敏 env 差异、`legacy_token`、`approval_token` 与 `call_id`。脱敏仍由 `redact` 覆盖整个请求。
- `src/coding_agent/cli/transcript.py` `formatted`：交互区内容超出视口且贴底时，首行提示“上方还有 N 行，PageUp 浏览”，让被移出视口的内容可被发现并用 PageUp/PageDown 找回；不改变 `ansi_lines`、提交渲染或非交互输出。

## 验证

- 新增定向：紧凑去重与分页完整可见、超长命令溢出提示与翻页、真实 80×24 `Vt100_Output` PromptSession 渲染与翻页、Ctrl+O 展开长参数中段。
- 审批相关 `test_approval.py` **31 通过 / 2 跳过**；相邻 `test_transcript.py`、`test_chat.py`、`test_session_cli.py`、`test_diagnostics.py`、`test_ui_settings.py` **90 通过 / 4 跳过**。
- 完整离线全量 `uv run --extra dev pytest -q` **910 通过 / 59 跳过**（基线 906/59 + 新增 4），无失败。
- 证据目录 `D:/temp/li-fix007-20261205-evidence/`：复现/量化脚本、全量日志与可重放补丁；补丁字节、SHA-256 与干净回放 tree 登记在当天台账 `20261205-05`。
- 补丁相对基线 `787b236` 生成；干净副本 `git apply --index --binary` 退出 0，回放 tree 与工作副本一致，`git diff --check` 干净。

## 未覆盖 / 限制

- 未在真实 Windows Terminal 手工截图复核；真实 PromptSession 验证使用 `Vt100_Output` 的 80×24 尺寸，不是人工视觉验收。
- 极长命令（超过约一屏）仍需 PageUp/PageDown 翻阅；本轮保证可找回与可完整查看，不承诺一次显示全部。
- 真实外部模型 ASK 未在本轮重跑；沿用既有真实 ASK 记录与合成安全 ASK。
- 不纳入真实视觉/新提供商、网关确切窗口、真实 OAuth/账单、外部包仓、公网部署、最终公开测评。

## 提交状态

- 仅独立副本内修改，未提交、未合并、未推送、无 PR；主 `main` 与远端保持 `787b236` 不变。
- 待独立审核后再决定提交。
