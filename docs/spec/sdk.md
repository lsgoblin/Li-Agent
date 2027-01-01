# Python SDK

`coding_agent.sdk` 提供异步的 `AgentSession`，并导出 `Config`、`AgentState`、`RunEvent`、`HarnessProfile`、`Service`。在同一 asyncio 事件循环中使用会话句柄。SDK 与 CLI、RPC 共用 `coding_agent.host.runtime` 运行入口和会话日志。

```python
import asyncio

from coding_agent.sdk import AgentSession, Config


async def main():
    config = Config.from_env(workspace=".")
    session = AgentSession(config)

    def show_text(event):
        if event.kind == "text_delta":
            print(event.data["text"], end="", flush=True)

    unsubscribe = session.subscribe(show_text)
    try:
        result = await session.submit("说明 README 中的启动步骤")
    finally:
        unsubscribe()

    if result.finished:
        reopened = AgentSession(config, session_id=result.session_id)
        await reopened.resume()
        await reopened.submit("给出最短的运行命令")


asyncio.run(main())
```

| 方法或属性 | 行为 |
| --- | --- |
| `AgentSession(config, *, session_id=None, preset=None, store=None)` | 创建句柄。可指定预设或传入由调用方持有的存储实例。提供已有 ID 时，在首次运行操作时加载和校验，不能更换已绑定的预设。 |
| `await session.submit(message)` | 非空文本。首轮在所选存储中创建会话，后续按应用规则追加一轮。 |
| `await session.resume()` | 加载并恢复已有会话。会话已完成时读取已保存状态，无额外模型请求。 |
| `session.session_id` | 新句柄初始为 `None`。在 `run_start` 通知前绑定 ID。如果首条记录已写入但运行提前取消或失败，收尾后仍可获取该 ID。 |
| `session.subscribe(callback)` | 注册同步或异步回调，返回可重复调用的退订函数。接收注册后的事件。 |
| `session.cancel()` | 请求取消当前运行。返回 `True` 表示已发出新的取消请求，空闲或已在收尾时返回 `False`。 |

一个句柄同时执行一轮。并发提交或恢复抛出 `RuntimeError`。不同句柄访问同一会话时，由存储的会话锁协调。默认磁盘存储可以跨进程重开。若传入 [MemorySessionStore](../../src/coding_agent/plugins/session/memory/store.py)，另一句柄重开时必须同时传入同一个 `store` 实例和会话 ID。仅传相同目录无法取回临时记录。

无会话可恢复、输入非法或会话状态禁止续接时抛出易读的异常。指定 ID 在当前存储中不存在时抛出 `FileNotFoundError`。正常返回的 `AgentState` 可通过 `finished` 和 `stop_reason` 区分完成、未完成和模型错误。审批、未决工具、工作区绑定以及恢复和追加的区别沿用[会话恢复约束](runtime-events.md#会话日志与恢复边界)。

从其他协程调用 `cancel()` 后，等待原 `submit()` 或 `resume()`。取消向调用方传播为 `asyncio.CancelledError`，等运行时清理完成并释放会话锁后才结束等待。调用方取消自己的等待任务也会触发同一收尾。之后可按保存状态决定是否调用 `resume()`。

回调按注册顺序接收各自的 `RunEvent` 副本，没有历史重放。普通异常只退订失败回调，日志记录异常类型。异步回调在事件分发过程中被等待，适合做短小的处理。原始事件可能含项目正文和工具结果，输出与保管由集成调用方负责。见 [运行事件协议](runtime-events.md)。

宿主可用 [STOP 文件](../product/manual.md#permissions) 阻止后续运行时请求。工具调用的准备结果只能消费一次。coding_agent.plugins 的 INFO 日志区分 denied、revoked、dispatch、pending、success、failure 和 unknown，包含工具名，不记录参数。dispatch 表示交给工具处理，不能推断外部副作用已完成。标准输入 RPC 与 TCP 请求帧上限均为 1 MiB，标准输入超长帧会读到换行后报告错误。

Config 的关键字参数 max_model_requests、max_tool_calls、max_active_seconds、max_parallel_calls 和 security_audit 对应[用户设置和计数语义](../product/manual.md#调用限额与安全记录)。内部存储查询 coding_agent.host.security.security_report(store, session_id) 返回同一个委派组的计数与最近事件副本。查询仅供持有存储访问权的宿主调用。active_ns 表示累计活跃纳秒，parallel 表示当前占用的并发槽数。parallel_limit、time_exhausted 表示拒绝新分发，stop_cancelled、time_cancelled 表示发起在途取消。事件不保存工具参数、输出或异常正文，第三方工具只记录类别。当前不能从事件识别具体审批人。

RPC 鉴权帧和普通请求均拒绝重复字段。普通请求只接受命令类型和可选短字符串或整数 id。submit 和 new 另接收 message，旧客户端附带的 permissions 和 approval_policy 被忽略。禁止通过消息指定其他会话、运行标识和审批凭证。未知命令不回显原文。

JSONL、RPC 和终端流式展示按消息和通道过滤已知凭据的跨片前缀。异常终止丢弃不确定尾部，缓存溢出时保守遮盖。TCP 额外过滤本连接令牌。审批动态字段按单行呈现。过滤只作用于展示副本，SDK 原始事件、原始会话和图片仍需独立保护。

## 第三阶段的 Python 导入迁移

严格七项版本移除根初始化和旧内部模块，这是 Python 导入的不兼容变更。发布前替换下列调用，并重装配套控制台脚本。已有会话直接使用原目录。

| 原调用 | 对应入口 |
| --- | --- |
| `from coding_agent import __version__` | `from importlib.metadata import version` 后读取 `version("Li-Agent")` |
| `coding_agent.config.Config`、直接调用 `coding_agent.app` | 从 `coding_agent.sdk` 导入 `Config`、`AgentSession`。单独管理审批、压缩与历史时用现有 CLI 或 RPC 命令。仓内高级调用在 `coding_agent.host.runtime`，不属于 SDK 导出 |
| `coding_agent.core.tools` | [工具注入](tools.md#应用注入bashoptions)改从 `coding_agent.host.tools` 导入。未安装 Shell 时不能取得 `create_bash_tool` |
| `coding_agent.cli.rpc`、`coding_agent.cli.rpc_tcp` | 使用 `li-agent rpc`，TCP 只在显式传入监听参数时启用。受信嵌入方可按当前组合和禁用列表调用 `coding_agent.host.entry.rpc_entry(profile, disabled=disabled)`，分别读取 `.stdio` 和 `.tcp`，每次读取复核来源 |
