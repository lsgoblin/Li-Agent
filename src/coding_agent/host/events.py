"""插件事件沿用 RunEvent；一次运行对应一次会话接入与释放，不改变外部事件协议。"""

from dataclasses import replace
from uuid import uuid4

from agent_core.events import RunEvent
from coding_agent.core.disk import run_disk
from coding_agent.plugin_runtime.hooks import decide
from coding_agent.host.storage import end_turn_state


class PluginEvents:
    def __init__(self, extensions, config, state, *, protected=()):
        self.protected = protected
        self.extensions = extensions
        self.config = config
        self.event = RunEvent("session_start", uuid4().hex, 0, state.session_id, state.step, {})
        self.failed = False

    async def authorized(self):
        from coding_agent.core.extensions import can_borrow_extensions, sources_current
        return not self.extensions.active or (
            await run_disk(can_borrow_extensions, self.extensions, self.config)
            and await run_disk(sources_current, self.extensions)
        )

    async def emit(self, kind, **data):
        if await self.authorized():
            await self.extensions.emit(replace(self.event, kind=kind, data=data))

    async def allow(self, kind, **data):
        if not await self.authorized() or not await decide(
            self.extensions, kind, session_id=self.event.session_id, step=self.event.step, **data
        ):
            return False
        if kind == "before_model_request" and self.protected:
            from coding_agent.host.policy import selected
            for plugin_id in self.protected:
                if not await run_disk(selected, self.config, plugin_id):
                    return False
        return not await run_disk(self.config.execution_stopped) and await self.authorized()

    async def start(self):
        if not await self.allow("before_agent_start"):
            return False
        await self.emit("agent_start")
        return True

    async def observe(self, event):
        self.event = event
        if event.kind == "run_start":
            await self.emit("session_start")
        if await self.authorized():
            await self.extensions.emit(event)
        if event.kind == "turn_end":
            end_turn_state()
        elif event.kind == "message_end":
            await self.emit("after_model_response", purpose="main", **event.data)
        elif event.kind == "error" and not self.failed:
            self.failed = True
            await self.emit("agent_error", **event.data)
        elif event.kind == "run_end":
            await self.emit("agent_end", **event.data)
            await self.emit("session_end", **event.data)

    async def before_compaction(self, manual):
        if not await self.allow("before_compaction", manual=manual):
            raise OverflowError("插件策略拒绝压缩")

    async def after_compaction(self, manual):
        await self.emit("after_compaction", manual=manual)
