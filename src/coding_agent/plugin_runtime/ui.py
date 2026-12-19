"""插件实例独占的 UI 贡献。只有交互宿主可接收消息和提问。"""


class PluginUI:
    def __init__(self, name, sanitize):
        self.name = name
        self.sanitize = sanitize
        self.host = None
        self.status = {}
        self.widgets = {}
        self.renderers = {}
        self.shortcuts = {}
        self.pending = []
        self.closed = False

    def close(self):
        self.closed = True
        self.host = None
        for items in (self.status, self.widgets, self.renderers, self.shortcuts, self.pending):
            items.clear()

    def notify(self, text):
        if self.closed:
            return
        text = self.sanitize(str(text))
        if self.host:
            self.host.notify(f"[{self.name}] {text}")
        elif len(self.pending) < 16:
            self.pending.append(text)

    async def input(self, question):
        if self.host and not self.closed:
            response = await self.host.ask(f"[{self.name}] {self.sanitize(question)}")
            if not self.closed:
                return response
        return None

    async def confirm(self, question):
        answer = await self.input(question + " [y/N]")
        return bool(answer and answer.strip().lower() in {"y", "yes"})

    async def select(self, question, options):
        if not isinstance(options, (tuple, list)) or not options or not all(isinstance(o, str) for o in options):
            raise ValueError("单选需要非空文本列表")
        options = tuple(options)
        choices = "  ".join(f"{i}. {value}" for i, value in enumerate(options, 1))
        answer = await self.input(f"{question}  {choices}")
        if answer is not None:
            for index, value in enumerate(options, 1):
                if answer.strip() == str(index):
                    return value
        return None

    def _set(self, target, key, text):
        if self.closed:
            return
        if text is None:
            target.pop(key, None)
        else:
            target[key] = self.sanitize(str(text))

    def set_status(self, key, text):
        self._set(self.status, key, text)

    def set_widget(self, key, text):
        self._set(self.widgets, key, text)

    def _register(self, target, key, callback):
        if self.closed or not isinstance(key, str) or not key or key in target or not callable(callback):
            raise ValueError("UI 注册无效或重名")
        target[key] = callback

    def register_tool_renderer(self, tool, callback):
        self._register(self.renderers, tool, callback)

    def register_shortcut(self, key, callback):
        self._register(self.shortcuts, key, callback)
