# MCP 审批与安全分支集成验收

共同基线 7d8d66a，审批端 dcd8bf5，安全端 465e1d3。对应 LOCAL-03.3、LOCAL-01.30、31、33。两端原始证据见[逐次审批](log-20261222-mcp-approval.md)和[安全验证](log-20261222-linux-security.md)。

## 合并取舍

解决 6 个源码和 3 个文档文件的冲突。审批标记保留创建时间、权限和契约 4 绑定，模型视图剔除内部字段。批准时保留委派限制，独立核对 MCP 目标与声明。终端字段转义、敏感参数过滤和流式脱敏同时生效。自动合并曾将 MCP 批准执行归为 approved_bash，集成时改用实际工具名交给安全层归类。测试检查 mcp 的 dispatch、success 和独立服务日志。

## Linux 离线验证

OrbStack codex-test，临时 HOME，独立用户和网络命名空间，仅回环，清空继承、环境、有效和边界能力。按 Git 白名单传输 src、tests、scripts、evals、项目说明、元数据、锁文件及冻结统计，排除用户配置和会话。uv 离线冻结同步全部可选依赖。336 文件在运行前后按 SHA-256 核对，清单摘要为 `0d1053e00fcce8840cfdb43da354d575fe0ed518b304854e90f9f02f101f6048`。

- 首次 1672 通过、82 跳过、4 失败。新增崩溃用例初次因子进程 HOME 不同触发绑定拒绝，统一夹具目录后 1673 通过、82 跳过、4 失败。四项分别为三项基准 CSV 缺失和一项终端折行拆开脱敏占位符。
- 补入基准 CSV，180 列、TERM=xterm-256color，临时 HOME 启用 Bubblewrap。1674 通过、76 跳过、9 失败。Bubblewrap 拒绝继承额外能力的启动进程。清空全部能力并核对 /proc/self/status 后重跑。
- `pytest -q -rs --tb=short` 用时 118.58 秒，1683 通过、76 跳过、0 失败。59 项需模型 API，12 项需 Windows 或 WSL，5 项缺分词文件。
- 单独复跑 MCP、审批、安全边界、接续、沙箱限制、工具环境及 Web runtime，103 通过、2 项真实 API 跳过。包含服务已收到调用后取消、超时、决定及结果写入失败。新增[进程竞争与强杀](../../tests/coding_agent/test_mcp.py)在服务返回、结果写入前阻塞，竞争批准和恢复均遇锁。杀死持锁进程后可重新取锁，状态为 interrupted_tools，恢复和再次批准均被拒绝，服务只记录一次 lookup 17。不能保证外部操作恰好执行一次。

临时证据在 codex-test 的 /tmp/int.Vjiafd 下，保留 full2.log、final/probe.log、final/final.log、final/crash.log、release/release.log、release/clean.log、release/focus.log 和 release/int.sha。重启可能丢失。未重跑三容器长压。

## 真实模型与审核边界

独立 macOS 客户端用临时 HOME 和合成工单请求配置的模型。首次 PermissionDeniedError，模型列表可访问且含目标模型，复核实际请求仍为 HTTP 403。两次均未进入审批，无法判定真实模型接续。未向 Linux 复制密钥。上述离线结果只验证宿主行为。提交前自查与独立审核分开登记，最终 Git 状态见本地台账 20261222-35。
