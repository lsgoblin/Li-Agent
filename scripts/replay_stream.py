"""Offline Rich Live benchmark. Compare the old per-event path with the current renderer."""
from io import StringIO
from time import perf_counter, process_time
from unittest.mock import patch

from rich.console import Console

from agent_core.events import RunEvent
from coding_agent.host.console import render


def replay(mode, count):
    pieces = [f"片段{i:04d} " for i in range(count)]
    events = [RunEvent("text_delta", "r", i, "s", 1, dict(text=s, message_index=1))
              for i, s in enumerate(pieces)]
    events.append(RunEvent("message_end", "r", count, "s", 1))
    console = Console(file=StringIO(), force_terminal=True, _environ={"TERM": "xterm"}, width=80, height=24)
    times = dict(layout=0., refresh=0., close=0.)
    frames = 0

    def timed(key, fn, *args, **kwargs):
        start = perf_counter()
        result = fn(*args, **kwargs)
        times[key] += perf_counter() - start
        return result

    with patch.object(render, "console", console):
        renderer = render.StreamRenderer("offline")
        view, live = renderer.transcript, renderer.live
        layout, update = view.live_lines, live.update

        def measure(width, height):
            nonlocal frames
            frames += 1
            if mode == "old":
                return timed("layout", view.ansi_lines, width)[-height:]
            return timed("layout", layout, width, height)

        view.live_lines = measure
        live.update = lambda *a, **kw: timed("refresh", update, *a, **kw)
        cpu, start = process_time(), perf_counter()
        received = []
        for i, event in enumerate(events):
            if i < count:
                received.append(event.data["text"])
            if mode != "off":
                if mode == "old":
                    renderer._next_frame = 0
                renderer(event)
            if i == 0:
                first = perf_counter() - start
            if i == count - 1:
                last = perf_counter() - start
        if mode != "off":
            live.update = update
            timed("close", renderer.close)
            assert view.blocks[0]["text"] == "".join(pieces)
        elapsed, cpu = perf_counter() - start, process_time() - cpu
        assert received == pieces
        print(mode, count, frames, *(round(t * 1000, 3) for t in
                                      (first, last, elapsed, cpu, *times.values())))


if __name__ == "__main__":
    print("mode chunks frames first_ms last_ms total_ms cpu_ms layout_ms update_ms close_ms")
    for n in (8, 512):
        for mode in ("old", "off", "live"):
            replay(mode, n)
