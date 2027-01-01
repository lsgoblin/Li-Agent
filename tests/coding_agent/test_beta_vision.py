"""Offline contracts only. Scripted calls do not test visual understanding."""

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from threading import Event

import pytest
from PIL import Image

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.plugins.entry.plugin_view import inspect_turn
from coding_agent.host.images import MAX_IMAGE_BYTES, image_token_estimate, to_wire_messages
from coding_agent.host.session.store import SessionStore
from coding_agent.plugins.filesystem import read_image
from coding_agent.host.builder import AgentBuilder
from tests.coding_agent.test_delegation import configuration


@pytest.fixture
def vision(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    root = tmp_path / "repo"
    root.mkdir()
    Image.new("RGB", (4, 3), "red").save(root / "shot.png")
    return replace(configuration(root), image_models=("local-model",), fallback_models=("text",))


@pytest.mark.parametrize("ext", ["png", "jpeg", "jpg", "webp"])
async def test_formats(vision, ext):
    path = Path(vision.workspace) / f"file.{ext}"
    Image.new("RGB", (3, 3)).save(path)
    result = await read_image.execute(path.name, workspace_root=vision.workspace)
    assert result.ok and result.images[0]["size"] == path.stat().st_size
    assert result.images[0]["data"] not in repr(result)


async def test_reject(vision):
    root = Path(vision.workspace)
    png = (root / "shot.png").read_bytes()
    (root.parent / "outside.png").write_bytes(png)
    (root / "link.png").symlink_to(root.parent / "outside.png")
    (root / "wrong.jpg").write_bytes(png)
    (root / "bad.png").write_bytes(png[:24])
    (root / "large.png").write_bytes(png + bytes(MAX_IMAGE_BYTES))
    Image.new("1", (8193, 1)).save(root / "wide.png")
    Image.new("1", (4001, 4000)).save(root / "pixels.png")
    for name in ("../outside.png", "link.png", "wrong.jpg", "bad.png", "large.png",
                 "wide.png", "pixels.png", "absent.png", "."):
        result = await read_image.execute(name, workspace_root=vision.workspace)
        assert not result.ok and not result.images, name


async def test_cancel(vision, monkeypatch):
    started, release = Event(), Event()
    original = read_image.load_image

    def wait(*args, **kwargs):
        started.set()
        release.wait(3)
        return original(*args, **kwargs)

    monkeypatch.setattr(read_image, "load_image", wait)
    task = asyncio.create_task(read_image.execute("shot.png", workspace_root=vision.workspace))
    assert await asyncio.to_thread(started.wait, 2)
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert [p.name for p in Path(vision.workspace).iterdir()] == ["shot.png"]


@pytest.mark.parametrize("preset,enabled", [("coding", True), ("minimal", False), ("review", False)])
async def test_inspection(vision, preset, enabled):
    cfg = replace(vision, preset=preset, discovery_tools=True)
    agent = await AgentBuilder.build(cfg)
    async with agent.turn([]) as caps:
        tool = caps.registry.get("read_image") if enabled else None
        assert ("read_image" in caps.registry.names()) == enabled
        assert ("tool:read_image" in [s.name for s in caps.preview.sections]) == enabled
        if tool:
            assert not (await tool.execute(path="shot.png", full_access=True)).ok
    if tool:
        assert not (await tool.execute(path="shot.png")).ok
    output = await inspect_turn("/tools", cfg, None, None, None)
    assert ("read_image · builtin.filesystem" in output) == enabled
    assert "本会话未调用" in output
    if not enabled:
        assert "本轮未开放" in output


async def test_feedback_and_text_followup(vision, monkeypatch):
    root = Path(vision.workspace)
    css = root / "page.css"
    css.write_text("color: blue;")
    calls = []

    async def stream(messages, tools, **kwargs):
        calls.append((messages, [t["function"]["name"] for t in tools]))
        if len(calls) <= 2:
            name, args = [("read_image", {"path": "shot.png"}),
                          ("edit", {"path": "page.css", "old_string": "blue", "new_string": "red"})][len(calls)-1]
            yield StreamEvent("tool_call", tool_call_id=str(len(calls)), tool_name=name,
                              tool_args_raw=json.dumps(args))
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="ok")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("inspect", vision)
    assert state.finished and css.read_text() == "color: red;"
    assert "read_image" in calls[0][1]
    tool, image = calls[1][0][-2:]
    assert tool["tool_call_id"] == "1" and "images" not in tool
    assert image["role"] == "user" and image["content"][1]["image_url"]["url"].startswith("data:image/png;")
    store = SessionStore(vision.session_dir)
    sid = state.session_id
    (root / "shot.png").unlink()
    saved = store.load(sid)
    assert image_token_estimate(saved.messages) == 1600
    result = next(m for m in saved.messages if m.get("images"))
    assert image in to_wire_messages(saved.messages)
    assert "有调用请求" in await inspect_turn("/tools", vision, None, store, sid)
    await app.switch_model(sid, "text", vision, store=store)
    await app.submit_turn(sid, "continue", vision, store=store)
    messages, names = calls[-1]
    assert "read_image" not in names and "历史截图已省略" in str(messages)
    assert "image_url" not in str(messages) and result["images"][0]["data"] not in str(messages)
    assert image_token_estimate(store.load(sid).messages) == 1600
    result["images"][0].pop("data")
    with pytest.raises(ValueError, match="图片"):
        store.append_step(sid, saved)


async def test_budget_and_batch(vision):
    from coding_agent.plugins.context.summary.strategy import compact
    from coding_agent.plugins.context.budget.policy import CompactPolicy

    screenshot = await read_image.execute("shot.png", workspace_root=vision.workspace)
    calls = [{"id": key, "function": {"name": name, "arguments": "{}"}}
             for key, name in (("one", "read_image"), ("two", "read"))]
    messages = [{"role": "user", "content": "check"}, {"role": "assistant", "tool_calls": calls},
                {"role": "tool", "tool_call_id": "one", "content": "shot", "images": screenshot.images},
                {"role": "tool", "tool_call_id": "two", "content": "text"}]
    with pytest.raises(OverflowError, match="截图"):
        compact(messages, CompactPolicy(1200), protected_results=set())
    wire = to_wire_messages(messages)
    assert [m["role"] for m in wire] == ["user", "assistant", "tool", "tool", "user"]
    assert "one" in wire[-1]["content"][0]["text"]


@pytest.mark.parametrize("enabled", [True, False])
async def test_optional_tools_and_skills(vision, enabled):
    folder = Path.home() / ".coding-agent/skills/check"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\nname: check\ndescription: Check styles\n---\nprivate-body")
    cfg = replace(vision, no_skills=not enabled, discovery_tools=enabled,
                  enabled_plugins=("builtin.filesystem", "builtin.todo", "builtin.skills",
                                   "builtin.search", "builtin.shell") if enabled else None)
    agent = await AgentBuilder.build(cfg)
    async with agent.turn([]) as caps:
        prompt = caps.preview.text
        assert ("Check styles" in prompt) == enabled
        assert "private-body" not in prompt
        assert ("Skip simple tasks" in prompt) == enabled
        assert ("Locate symbols" in prompt) == enabled
        assert ("scoped read-only shell search" in prompt) != enabled
        assert "Run builds and tests" in prompt and "prefer edit" in prompt
        if enabled:
            tool = caps.registry.get("read")
            result = await tool.execute(path=str(folder / "SKILL.md"))
            assert result.ok and "private-body" in result.content
            folder.rename(folder.with_name("old"))
            folder.mkdir()
            (folder / "SKILL.md").write_text("changed")
            assert not (await tool.execute(path=str(folder / "SKILL.md"))).ok


async def test_cancel_does_not_complete_todo(vision, monkeypatch):
    from coding_agent.host.commands import dispatch

    cfg = replace(vision, enabled_plugins=("builtin.todo",))
    store = SessionStore(cfg.session_dir)
    sid = store.new_session("track", workspace=cfg.workspace)
    agent = await AgentBuilder.build(cfg)
    with pytest.raises(asyncio.CancelledError):
        with store.claim(sid):
            async with agent.turn([]) as caps:
                execute = caps.registry.get("todo").execute
                assert (await execute(items=[{"task": "verify", "status": "in_progress"}])).ok
                raise asyncio.CancelledError
    assert not (await execute(items=[{"task": "verify", "status": "done"}])).ok
    assert dispatch("/todo", [], cfg, store, sid)[1] == "[in_progress] verify"


async def test_image_scope_and_disable(vision):
    root = Path(vision.workspace)
    outside = root.parent / "outside.png"
    outside.write_bytes((root / "shot.png").read_bytes())
    for mode in ("read-only", "workspace-write", "full-access"):
        agent = await AgentBuilder.build(replace(vision, permissions=mode))
        async with agent.turn([]) as caps:
            execute = caps.registry.get("read_image").execute
            assert (await execute(path="shot.png")).ok
            assert (await execute(path=str(outside))).ok == (mode == "full-access")
    for cfg in (replace(vision, disabled_plugins=("builtin.filesystem",)),
                replace(vision, allowed_tools=("read",)), replace(vision, model="text")):
        agent = await AgentBuilder.build(cfg)
        async with agent.turn([]) as caps:
            assert "read_image" not in caps.registry.names()
            assert "read_image" not in caps.preview.text


@pytest.mark.parametrize("model", ["local-model", "text"])
async def test_resume_after_screenshot(vision, monkeypatch, model):
    requests = []

    async def stream(messages, tools, **kwargs):
        requests.append(messages)
        if len(requests) == 1:
            yield StreamEvent("tool_call", tool_call_id="shot", tool_name="read_image",
                              tool_args_raw='{"path":"shot.png"}')
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="ok")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("inspect", replace(vision, max_steps=1))
    assert state.stop_reason == "max_steps"
    (Path(vision.workspace) / "shot.png").unlink()
    await app.switch_model(state.session_id, model, vision)
    resumed = await app.resume_task(state.session_id, vision)
    assert resumed.finished and len(requests) == 2
    assert ("image_url" in str(requests[-1])) == (model == "local-model")
    assert image_token_estimate(resumed.messages) == 1600


@pytest.mark.parametrize("preset", ["coding", "minimal", "review"])
async def test_chat_inspection_matches_request(vision, preset, monkeypatch, capsys):
    from tests.coding_agent.test_plugin_commands import script

    cfg = replace(vision, preset=preset, discovery_tools=True)
    requests = []

    async def capture(messages, tools, **kwargs):
        requests.append([t["function"]["name"] for t in tools])
        yield StreamEvent("text_delta", text="ok")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", capture)
    output = await script(cfg, monkeypatch, capsys, "/plugins", "/tools", "/prompt sections",
                          "/capabilities", "check")
    names, = requests
    assert "工具：" + "、".join(names) in output
    assert "builtin.filesystem · 已选用" in output
    for name in names:
        assert f"{name} · builtin." in output and f"tool:{name} ·" in output
    assert ("read_image" in names) == (preset == "coding")
    assert "本会话未调用" in output


async def test_denied_screenshot_batch_can_recover(vision, monkeypatch):
    root = Path(vision.workspace)
    folder = root / ".li-checks"
    folder.mkdir()
    png = (root / "shot.png").read_bytes()
    paths = [root.parent / f"crop-{n}.png" for n in range(3)]
    for path in paths:
        path.write_bytes(png)
    (folder / "retry.png").write_bytes(png)
    requests = []

    async def stream(messages, tools, **kwargs):
        requests.append(messages)
        if len(requests) == 1:
            for i, path in enumerate(paths):
                yield StreamEvent("tool_call", tool_call_id=str(i), tool_name="read_image",
                                  tool_args_raw=json.dumps({"path": str(path)}))
        elif len(requests) == 2:
            yield StreamEvent("tool_call", tool_call_id="retry", tool_name="read_image",
                              tool_args_raw='{"path":".li-checks/retry.png"}')
        else:
            yield StreamEvent("text_delta", text="ok")
            yield StreamEvent("done", finish_reason="stop")
            return
        yield StreamEvent("done", finish_reason="tool_calls")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("inspect", vision)
    assert state.finished and len(requests) == 3
    assert ".li-checks/" in requests[0][0]["content"]
    denied = requests[1][-3:]
    assert [m["tool_call_id"] for m in denied] == ["0", "1", "2"]
    assert all("授权范围" in m["content"] and ".li-checks/" in m["content"] for m in denied)
    assert "image_url" not in str(denied)
    assert requests[2][-1]["content"][-1]["type"] == "image_url"
    assert len(set(state.recent_actions[:3])) == 3


async def test_repeated_denied_batch_across_resume(vision, monkeypatch):
    requests = []

    async def stream(messages, tools, **kwargs):
        requests.append(messages)
        for name in ("a", "b", "c"):
            yield StreamEvent("tool_call", tool_call_id=f"{len(requests)}-{name}",
                              tool_name="read_image", tool_args_raw=json.dumps({"path": f"../{name}.png"}))
        yield StreamEvent("done", finish_reason="tool_calls")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("inspect", replace(vision, max_steps=2))
    assert state.stop_reason == "max_steps"
    resumed = await app.resume_task(state.session_id, replace(vision, max_steps=4))
    assert resumed.stop_reason == "no_progress" and resumed.step == 3
    with pytest.raises(ValueError, match="no_progress"):
        await app.resume_task(state.session_id, vision)
    assert len(requests) == 3
