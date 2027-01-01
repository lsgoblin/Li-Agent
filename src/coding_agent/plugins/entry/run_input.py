"""运行期间的输入监听及尚未消费的方向调整、后续消息。"""

import asyncio
from collections import deque

from prompt_toolkit import PromptSession
from prompt_toolkit.patch_stdout import patch_stdout

from coding_agent.host.command_index import LOCAL_COMMANDS
from coding_agent.host.templates import PROMPT_PREFIX

from coding_agent.host.console.render import console


def subagent_args(message):
    parts = message.split(maxsplit=3)
    if parts[1:3] == ["group", "start"]:
        return parts[1:]
    if parts[1:2] == ["start"] and len(parts) == 4 and parts[3].split(maxsplit=1)[0] == "--model":
        return message.split(maxsplit=5)[1:]
    if parts[1:2] in (["start"], ["send"], ["steer"], ["follow"]):
        return parts[1:]
    return message.split()[1:]


class RunInput:
    def __init__(self):
        self.steering = deque()
        self.followups = deque()
        self.draft = ""
        self.exit_requested = False
        self.notify = console.print
        self.subagents = None

    def has_steering(self):
        return bool(self.steering)

    def pending(self):
        for mode, queue in (("steer", self.steering), ("follow", self.followups)):
            for index, text in enumerate(queue, start=1):
                self.notify(f"{mode}[{index}] {text}", markup=False, highlight=False, emoji=False)
        if not self.steering and not self.followups:
            self.notify("暂无排队输入。")

    def take(self, mode=None):
        if mode is None:
            mode = "steer" if self.steering else "follow"
        if mode not in ("steer", "follow"):
            raise ValueError("用法：/take [steer|follow]")
        queue = self.steering if mode == "steer" else self.followups
        if not queue:
            raise ValueError("所选队列为空。")
        self.draft = queue.popleft()

    def accept(self, message):
        text = message.strip()
        if not text:
            return
        command, *parts = text.split(maxsplit=1)
        if command == "/exit":
            self.exit_requested = True
        elif command == "/pending":
            self.pending()
        elif command in ("/steer", "/follow"):
            if not parts:
                self.notify(f"用法：{command} <消息>", markup=False)
                return
            if parts[0].strip().startswith("!"):
                self.notify("!/!! 只在空闲时执行，不能排队；请等本轮结束后再输入。", markup=False)
                return
            if parts[0].split(maxsplit=1)[0] in LOCAL_COMMANDS:
                self.notify("项目命令只能在空闲时直接输入，不能作为消息排队。")
                return
            queue = self.steering if command == "/steer" else self.followups
            queue.append(parts[0])
            self.notify("方向调整已排队，将在安全边界进入。" if command == "/steer" else "后续消息已排队。")
        elif text.startswith("!"):
            self.notify("运行中不执行 !/!! 本地 shell；请等本轮结束后再输入。", markup=False)
        elif text.startswith(("/skill:", PROMPT_PREFIX)):
            self.steering.append(message)
            label = "提示模板" if text.startswith(PROMPT_PREFIX) else "技能"
            self.notify(f"{label}调用已排队，将在安全边界验证并展开。")
        elif text.startswith("/"):
            self.notify("运行中可输入 /steer、/follow、/pending、/subagents 或 /exit；技能列表与刷新请在空闲时使用；/reload 也在空闲时生效。")
        else:
            self.steering.append(message)
            self.notify("方向调整已排队，将在安全边界进入。")

    async def run(self, turn, prompt):
        # 原生 PromptSession 提供运行中编辑；其他输入适配器沿用串行读取。
        if not isinstance(prompt, PromptSession):
            return await turn
        worker = asyncio.create_task(turn)
        reading = None

        def stop_worker():
            if not worker.done() and not worker.cancelling():
                worker.cancel()

        prompt._stop_running = stop_worker
        try:
            with patch_stdout(raw=True):
                while True:
                    if reading is None:
                        draft, self.draft = self.draft, ""
                        reading = asyncio.create_task(prompt.prompt_async(default=draft, handle_sigint=False))
                    done, _ = await asyncio.wait((worker, reading), return_when=asyncio.FIRST_COMPLETED)
                    if reading in done:
                        try:
                            message = reading.result()
                            parts = message.split() if isinstance(message, str) else []
                            if self.subagents and parts[:1] == ["/subagents"]:
                                await self.subagents(subagent_args(message), running=True)
                            else:
                                self.accept(message)
                        except EOFError:
                            self.exit_requested = True
                        reading = None
                    if self.exit_requested:
                        stop_worker()
                        await asyncio.gather(worker, return_exceptions=True)
                        return None
                    if worker in done:
                        return None if worker.cancelled() else worker.result()
        finally:
            if reading is not None:
                if not reading.done():
                    self.draft = prompt.default_buffer.text
                reading.cancel()
            stop_worker()
            try:
                await asyncio.gather(worker, *([reading] if reading is not None else []), return_exceptions=True)
            finally:
                prompt._stop_running = None
