"""Shared transcript mouse handling. Fullscreen layout lives in its own package."""

from prompt_toolkit.mouse_events import MouseButton, MouseEventType


def viewport_mouse(event, focus, scroll):
    if event.event_type == MouseEventType.SCROLL_UP:
        scroll(-3)
    elif event.event_type == MouseEventType.SCROLL_DOWN:
        scroll(3)
    elif event.event_type == MouseEventType.MOUSE_UP and event.button == MouseButton.LEFT:
        focus()
    else:
        return NotImplemented
    return None
