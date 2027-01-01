"""聊天终端独占输入。运行中提问暂时交还 PromptSession 的终端。"""

import asyncio
from copy import deepcopy
import inspect

from prompt_toolkit import PromptSession
from prompt_toolkit.filters import Condition
from prompt_toolkit.application import in_terminal, set_app

from coding_agent.plugins.entry.keys import FUNCTION_KEYS, resolve_bindings
from coding_agent.host.console.render import terminal_text


class ChatPluginUI:
    def __init__(self, notify):
        self.notify = notify
        self.lock = asyncio.Lock()
        self.prompt = None
        self.items = ()
        self.shortcuts = {}
        self.renderers = {}
        self.conflicts = set()
        self.bindings = []

    def _unbind(self):
        for keys, handler in self.bindings:
            keys.remove(handler)
        self.bindings.clear()

    def _bind(self, prompt, key):
        keys = prompt.key_bindings

        def available():
            view = prompt._transcript
            return (not getattr(prompt, "_stop_running", None) and not view.show_history
                    and view.review_index is None and key in self.shortcuts)

        @keys.add(key, filter=Condition(available), eager=True)
        def invoke(event):
            event.app.exit(result=(key, event.current_buffer.text))

        self.bindings.append((keys, invoke))

    def attach(self, group, prompt, ui, full_screen):
        self._unbind()
        self.prompt = prompt
        self.items = tuple(r.ui for r in group._runtimes() if r.active and r.ui is not None)
        bindings = resolve_bindings(ui.overrides(), full_screen=full_screen)
        reserved = {key for keys in bindings.values() for key in keys}
        self.shortcuts.clear()
        self.renderers.clear()
        for item in self.items:
            item.host = self
            for text in item.pending:
                self.notify(f"[{item.name}] {text}")
            item.pending.clear()
            for target, source in ((self.shortcuts, item.shortcuts), (self.renderers, item.renderers)):
                for key, fn in source.items():
                    if key in target or (target is self.shortcuts and (key in reserved or key not in FUNCTION_KEYS)):
                        conflict = (item.name, key)
                        if conflict not in self.conflicts:
                            self.notify(f"[{item.name}] UI 冲突或不支持，跳过 {key}")
                            self.conflicts.add(conflict)
                        continue
                    target[key] = (item, fn)
        for key in self.shortcuts:
            self._bind(prompt, key)

    def close(self):
        self._unbind()
        self.shortcuts.clear()
        self.renderers.clear()
        for item in self.items:
            item.host = None
        self.items = ()
        self.prompt = None

    async def ask(self, question):
        async with self.lock:
            prompt = self.prompt
            if prompt is None:
                return None
            text = terminal_text(question) + " > "
            try:
                if prompt.app.is_running:
                    with set_app(prompt.app):
                        async with in_terminal():
                            return await PromptSession().prompt_async(text)
                return await PromptSession().prompt_async(text)
            except (EOFError, KeyboardInterrupt):
                return None

    def lines(self):
        for item in self.items:
            if not item.closed:
                if item.status:
                    yield f"[{item.name}] " + " | ".join(item.status.values())
                for text in item.widgets.values():
                    yield from text.splitlines()

    def render(self, data):
        pair = self.renderers.get(data["tool_name"])
        if not pair or pair[0].closed or data.get("result") is None:
            return
        item, fn = pair
        try:
            text = fn(deepcopy(data["result"]))
            if inspect.iscoroutine(text):
                text.close()
            if not isinstance(text, str):
                raise ValueError("工具展示必须同步返回文本")
            item.notify(text)
        except (Exception, SystemExit, asyncio.CancelledError):
            self.notify(f"[{item.name}] 工具展示失败，保留默认结果")
