"""Inline transcript with a collapsible history panel."""

from prompt_toolkit.application.current import get_app
from prompt_toolkit.filters import Condition
from prompt_toolkit.layout import ConditionalContainer, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.dimension import Dimension

from ..interactive import Interactive


class Inline(Interactive):
    route = "chat", ()

    def layout(self, prompt, control):
        view = prompt._transcript

        def height():
            size = prompt.app.output.get_size()
            if view.review_index is not None:
                return max(1, size.rows - 4)
            if view.show_history:
                return max(1, size.rows - 5)
            return max(1, min(len(view.ansi_lines(size.columns)), size.rows - 8))

        area = Window(control, height=lambda: Dimension(min=1, preferred=height()),
                      dont_extend_height=True, wrap_lines=False)
        history = Window(FormattedTextControl(lambda: f" {view.history_key} 交互历史 · Esc 返回"),
                         height=1, style="reverse")
        prompt.layout.container.children[0:0] = [
            ConditionalContainer(history, Condition(lambda: view.show_history)),
            ConditionalContainer(area, Condition(view.has_visible_content)),
        ]

    def toolbar(self, prompt, status):
        prompt.bottom_toolbar = lambda: status.text(get_app().output.get_size().columns)

    def commit(self, console, view):
        if view is not None:
            if view.committed < len(view.blocks):
                console.print(view.renderable(console.width, interactive_cards=False))
            view.commit()

    def finish(self, console, view, state):
        if state.finished:
            self.commit(console, view)

    def display(self, console, feedback, action, *args, **kwargs):
        action(*args, **kwargs)


def register(ctx):
    verify = ctx.verify
    ctx.services.register("entry", lambda _: Inline(verify))
