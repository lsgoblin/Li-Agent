# Python SDK

`coding_agent.sdk` 提供异步的 `AgentSession`，并导出 `Config`、`AgentState`、`RunEvent`。在同一 asyncio 事件循环中使用会话句柄。SDK 与 CLI、RPC 共用 `coding_agent.app` 运行入口和会话日志。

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
| `AgentSession(config, session_id=None)` | 创建句柄并解析会话存储路径。提供已有 ID 时，在首次运行操作时加载和校验。 |
| `await session.submit(message)` | 非空文本。首轮创建持久会话，后续按应用规则追加一轮。 |
| `await session.resume()` | 加载并恢复已有会话。会话已完成时读取已保存状态，无额外模型请求。 |
| `session.session_id` | 新句柄初始为 `None`。在 `run_start` 通知前绑定 ID。如果首条记录已写入但运行提前取消或失败，收尾后仍可获取该 ID。 |
| `session.subscribe(callback)` | 注册同步或异步回调，返回可重复调用的退订函数。接收注册后的事件。 |
| `session.cancel()` | 请求取消当前运行。返回 `True` 表示已发出新的取消请求，空闲或已在收尾时返回 `False`。 |

一个句柄同时执行一轮。并发提交或恢复抛出 `RuntimeError`，不同句柄打开同一会话时由应用的文件锁协调。无会话可恢复、输入非法或持久状态禁止续接时抛出易读的异常。缺少指定 ID 对应的文件会抛出 `FileNotFoundError`。正常返回的 `AgentState` 可通过 `finished` 和 `stop_reason` 区分完成、未完成和模型错误。审批、未决工具、工作区绑定以及恢复和追加的区别沿用应用约束。

从其他协程调用 `cancel()` 后，等待原 `submit()` 或 `resume()`。取消向调用方传播为 `asyncio.CancelledError`，等运行时清理完成并释放会话锁后才结束等待。调用方取消自己的等待任务也会触发同一收尾。之后可按保存状态决定是否调用 `resume()`。

回调按注册顺序接收各自的 `RunEvent` 副本，没有历史重放。普通异常只退订失败回调，日志记录异常类型。异步回调在事件分发过程中被等待，适合做短小的处理。原始事件可能含项目正文和工具结果，输出与保管由集成调用方负责。见 [运行事件协议](runtime-events.md)。
