# Li-Agent 更新日志

## [v0.1.0-beta.1](https://github.com/lsgoblin/Li-Agent/releases/tag/v0.1.0-beta.1) · 首个公开测试版

Python 包版本为 `0.1.0b1`，需要 Python 3.12 或更高版本。可从 GitHub Release 下载 wheel、源码分发包和 `SHA256SUMS`，详见[安装步骤](README.md#安装预发布版)。

- 用 `li-agent init` 配置模型端点和模型名称，用 `li-agent doctor` 离线检查配置。
- 用 `chat` 持续对话，或用 `run` 执行单次任务。可读取和编辑文件、运行 Bash 命令、查看并恢复会话。
- 支持按次审批本地 MCP 工具调用。MCP、网页和浏览器工具需要另外安装依赖并配置授权，详见[产品说明书](docs/product/manual.md)。

### 使用限制

- 路径检查和命令审批无法隔离整个文件系统。请在可信项目中使用，处理不可信代码时使用独立容器或虚拟机。
- Windows 和 WSL 尚未完成本版验收。`li-agent update` 尚无自动更新源，请从 GitHub Releases 手动安装。
