from dataclasses import replace
from pathlib import Path

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from coding_agent.host.builder import AgentBuilder
from tests.coding_agent.plugin_runtime.test_discovery import plugin


async def test_preview_request_and_measurement_share_order(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    (tmp_path / "AGENTS.md").write_text("原文规则")
    config = Config(api_key="test", base_url="local", model="test", workspace=str(tmp_path),
                    session_dir=str(tmp_path / "sessions"), disabled_plugins=("builtin.shell",),
                    trust_project_extensions=True, plugin_grants={"project:demo": ("prompts",)})
    plugin(tmp_path, """
def register(ctx):
    ctx.prompts.register("dynamic", lambda env: "dynamic " + env.workspace.name, order=80)
    ctx.prompts.register("static", "static contribution", order=70)
    ctx.prompts.register("blocked", "Bash hint", requires=("bash",))
    ctx.prompts.register("bad", lambda env: 1/0)
""", capabilities=["prompts"])
    agent = await AgentBuilder.build(config)
    async with agent.turn([]) as caps:
        preview = caps.preview
        assert preview.text == caps.prompt[0] == "\n\n".join(text for _, text in preview.measurement)
        assert preview.text.startswith("You are") and "原文规则" in preview.text
        assert preview.text.index("static contribution") < preview.text.index("dynamic " + tmp_path.name)
        assert "bash" not in preview.text.lower()
        assert any(section.source == "demo" for section in preview.sections)
        assert any(section.source == "builtin.filesystem" for section in preview.sections)
        assert any("ZeroDivisionError" in d.message for d in caps.extensions.plugins["demo"].diagnostics)
    async with agent.turn([], activate=False) as check:
        assert check.preview == preview
    calls = []

    async def stream(messages, schemas, **kwargs):
        calls.append(messages[0]["content"])
        assert "bash" not in [schema["function"]["name"] for schema in schemas]
        yield StreamEvent("text_delta", text="done")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    await app.run_task("check", config)
    assert calls == [preview.text]
    agent = await AgentBuilder.build(replace(config, disabled_plugins=("demo", "builtin.coding")))
    async with agent.turn([]) as caps:
        assert "static contribution" not in caps.preview.text and "You are" not in caps.preview.text
