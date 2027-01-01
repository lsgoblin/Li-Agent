"""Fullscreen transcript with an independently scrollable sidebar."""

from prompt_toolkit.filters import Always
from prompt_toolkit.layout import Window
from prompt_toolkit.layout.dimension import Dimension
from rich.text import Text

from .sidebar import ChatSidebar

from ..interactive import Interactive


class Fullscreen(Interactive):
    route = "chat", ("--full-screen",)

    def layout(self, prompt, control):
        conversation = prompt.layout.container
        prompt.layout.current_control.focus_on_click = Always()
        conversation.children.insert(0, Window(control, height=Dimension(min=1, preferred=1, weight=100),
                                               wrap_lines=False))
        prompt._sidebar = ChatSidebar(prompt, conversation, control)

    def toolbar(self, prompt, status):
        prompt._sidebar.status = status
        prompt.bottom_toolbar = lambda: status.text(prompt._sidebar.chat_width)

    def commit(self, console, view):
        """Keep all blocks in the interactive transcript until exit."""

    def finish(self, console, view, state):
        view.freeze_history()

    def display(self, console, feedback, action, *args, **kwargs):
        with console.capture() as captured:
            action(*args, **kwargs)
        text = Text.from_ansi(captured.get()).plain.rstrip()
        if text:
            feedback(text)


def register(ctx):
    verify = ctx.verify
    ctx.services.register("entry", lambda _: Fullscreen(verify))
