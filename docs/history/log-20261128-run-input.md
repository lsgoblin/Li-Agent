# run 文件与 stdin 输入

- 日期与时区：2026-11-28 / Asia/Shanghai。关联 20261128-09、API-01.2。
- 隔离分支 `ao/li-agent-coding-4/root`，HEAD `98be4cf`。上一批独立审核通过的 24 文件补丁原样铺入索引，功能差异的基线 tree 为 `ecf7350dde03d78b5fc85252d0dfcdd93bbcabc3`。

`run` 支持 `TASK`、`--file PATH` 和 `--stdin`。仅在三者都省略且 stdin 已重定向时自动读取 stdin。文件与 stdin 按 UTF-8 读取，允许文件头 BOM，保留正文的换行和首尾空白。输入错误在启动 App 前写入 stderr 并返回 2。成功输入沿用现有 App、stdout 和退出码，操作示例见[产品说明书](../product/manual.md#为-run-提供任务)。

- 定向离线测试 170 通过、5 跳过。Bash 父进程退出后子进程超时用例首次因 0.3 秒内未捕获子进程输出而失败，单独复跑 1 通过，全量运行也通过。
- 全量离线测试 687 通过、56 跳过、1 失败。失败为已记录的 Ctrl+O 用例 `test_ctrl_o_toggles_tool_block_before_commit`，错误为 `Application is not running`。
- 已用安装后的 `li-agent`、Python 模块入口、Windows PowerShell 5.1 和 Git Bash 验证 6 条成功路径及 4 条失败路径。本机合成端点逐字符核对任务、无效输入的零请求和 stdout/stderr；交互 stdin 防挂读由 Typer 测试模拟 TTY。真实模型和原生 POSIX 终端未实跑。
- 交付待独立审核，功能差异未暂存、提交或发布。
