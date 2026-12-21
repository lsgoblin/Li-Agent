"""聊天管理命令与下一次请求共用同一工作区、权限和插件组合。"""

from dataclasses import replace
from pathlib import Path

from coding_agent import app
from coding_agent.cli import chat
from coding_agent.builtin.usage_monitor import report
from tests.coding_agent.harness.test_presets import host
from tests.coding_agent.plugin_runtime.test_discovery import plugin


async def script(config, monkeypatch, capsys, *commands):
    class Script:
        messages = iter([*commands, "/exit"])

        async def prompt_async(self, **kwargs):
            value = next(self.messages)
            return value() if callable(value) else value

    monkeypatch.setattr(chat, "new_prompt", Script)
    await chat.chat(config)
    captured = capsys.readouterr()
    return captured.out + captured.err


async def test_builtin_command_uses_registry(host, monkeypatch, capsys):
    from coding_agent.builtin import commands

    def register(ctx):
        ctx.commands.register("sample", "sample", lambda args, config, *_: (config, "registry-result", None))

    monkeypatch.setitem(commands.PLUGIN_COMMANDS, "/sample", ("builtin.plan", "sample"))
    monkeypatch.setitem(commands.ENTRIES, "builtin.plan", register)
    monkeypatch.setitem(chat.COMMANDS, "/sample", "sample")
    assert "registry-result" in await script(host, monkeypatch, capsys, "/sample")


async def test_chat_management_and_request(host, monkeypatch, capsys):
    root = Path(host.workspace)
    grants = ("tools", "commands", "prompts", "lifecycle")
    plugin(root, """
from pathlib import Path
from agent_core.tools import Tool, ToolResult
def note(text):
    with Path("log").open("a") as f: print(text, file=f)
async def echo(): return ToolResult(True, "ok")
def register(ctx):
    ctx.tools.register(Tool("ping", "plugin tool", {}, echo))
    ctx.prompts.register("identity", "hidden-prompt-value")
    ctx.commands.register("echo", "echo", lambda cmd:"echo-result")
    ctx.lifecycle.on_activate(lambda:note("start"))
    ctx.lifecycle.on_cleanup(lambda:note("stop"))
""", capabilities=grants)
    config = replace(host, trust_project_extensions=True, plugin_grants={"project:demo": grants})
    requests = []
    original = app.stream_chat

    async def capture(messages, tools, **kwargs):
        requests.append((messages[0]["content"], [s["function"]["name"] for s in tools]))
        async for event in original(messages, tools, **kwargs):
            yield event

    monkeypatch.setattr(app, "stream_chat", capture)
    text = await script(config, monkeypatch, capsys, "/plugins", "/plugins info demo", "/plugins reload",
                        "/plugins disable demo", "/plugins enable demo", "/plugins reload", "/echo",
                        "/plugins disable builtin.shell", "/plugins doctor", "/tools", "/prompt sections",
                        "/capabilities", "/presets", "hello", "/usage")
    assert len(requests) == 1
    prompt, names = requests[0]
    assert "ping" in names and "bash" not in names and "hidden-prompt-value" in prompt
    assert "identity · demo" in text and "hidden-prompt-value" not in text
    assert "工具：" + "、".join(names) in text and "ping · demo" in text
    assert "demo · 已停用" in text and "demo · 已激活" in text and "echo-result" in text
    assert "最近加载" in text and "ms" in text and "* coding" in text
    assert "输入 未知" in text and "输出 未知" in text
    assert Path("log").read_text().splitlines() == ["start", "stop", "start", "stop"]


async def test_diagnostic_and_unauthorized_entry(host, monkeypatch, capsys):
    root = Path(host.workspace)
    plugin(root, 'from pathlib import Path\nPath("bad").touch()\ndef register(ctx): pass')
    text = await script(host, monkeypatch, capsys, "/plugins info demo", "/plugins enable demo", "/plugins doctor")
    assert "未授权" in text and not Path("bad").exists()
    plugin(root, 'def register(ctx): raise RuntimeError("private-failure")')
    config = replace(host, trust_project_extensions=True, plugin_grants={"project:demo": ()})
    text = await script(config, monkeypatch, capsys, "/plugins doctor", "/plugins info demo")
    assert "RuntimeError" in text and "demo.py" in text and "private-failure" not in text
    assert "demo · 未加载" in text


async def test_bound_session_and_preset_limit(host, monkeypatch, capsys):
    text = await script(replace(host, preset="minimal"), monkeypatch, capsys,
                        "/plugins enable builtin.shell", "/tools", "/usage", "hello",
                        "/plugins disable builtin.filesystem", "/capabilities")
    assert "宿主或预设" in text and "builtin.usage_monitor 未启用" in text
    assert "会话已绑定插件组合" in text and "工具：read" in text
    assert "bash · builtin.shell" not in text


def test_usage_model_totals():
    usage = dict(prompt_tokens=0, completion_tokens=1, cache_read_tokens=None, cache_write_tokens=None)
    text = report([
        dict(model="one", elapsed=.2, usage=usage), dict(model="two", elapsed=.3, usage=None)])
    assert "会话 · 2 请求 · 累计 0.50s · 输入 未知 · 输出 未知" in text
    assert "one · 1 请求 · 累计 0.20s · 输入 0 · 输出 1" in text
    assert "two · 1 请求 · 累计 0.30s · 输入 未知" in text


async def test_reload_before_session_updates_request(host, monkeypatch, capsys):
    source = 'def register(ctx): ctx.prompts.register("old", "value")'
    entry = plugin(Path(host.workspace), source, capabilities=["prompts"])
    config = replace(host, trust_project_extensions=True, plugin_grants={"project:demo": ("prompts",)})

    def update():
        entry.write_text(source.replace("old", "changed"))
        return "/plugins reload"

    text = await script(config, monkeypatch, capsys, update, "/prompt sections", "hello", "/usage")
    assert "changed · demo" in text and "会话 · 1 请求" in text


async def test_hook_error_has_source_without_exception_body(host, monkeypatch, capsys):
    plugin(Path(host.workspace), """
def fail(data):
    raise RuntimeError("hidden-hook-body")
def register(ctx):
    ctx.hooks.register("before_model_request", fail)
""", capabilities=["hooks"])
    config = replace(host, trust_project_extensions=True, plugin_grants={"project:demo": ("hooks",)})
    text = await script(config, monkeypatch, capsys, "hello", "/plugins doctor")
    assert "决策 Hook before_model_request" in text and "RuntimeError" in text and "demo.py" in text
    assert "hidden-hook-body" not in text


async def test_open_with_explicitly_restored_selection(host, monkeypatch, capsys):
    text = await script(host, monkeypatch, capsys, "/plugins disable builtin.shell", "hello", "/new",
                        "/plugins disable builtin.shell", "/open last", "/usage", "/capabilities")
    assert "会话 · 1 请求" in text and "已选内置及活动扩展：" in text
    assert "builtin.shell" not in text.split("已选内置及活动扩展：")[-1]


async def test_prompt_stats(host, monkeypatch, capsys):
    plugin(Path(host.workspace), """
from pathlib import Path
def dynamic(env):
    with Path("count").open("a") as f: f.write("x")
    return "hidden-body"
def register(ctx):
    ctx.prompts.register("sample", dynamic)
""", capabilities=["prompts"])
    config = replace(host, trust_project_extensions=True, plugin_grants={"project:demo": ("prompts",)})
    text = await script(config, monkeypatch, capsys, "/prompt", "/prompt sections", "/prompt stats")
    assert text.count("sample · demo") == 3 and "hidden-body" not in text
    assert "变换前" in text and "Token" in text and "Schema" in text
    assert Path("count").read_text() == "xxx"


async def test_prompt_privacy(host, monkeypatch, capsys):
    root = Path(host.workspace)
    (root / "AGENTS.md").write_text("rule-sentinel")
    plugin(root, 'def register(ctx): ctx.prompts.register("custom", "external-sentinel")', capabilities=["prompts"])
    config = replace(host, trust_project_extensions=True, plugin_grants={"project:demo": ("prompts",)})
    text = await script(config, monkeypatch, capsys, "/prompt show", "/prompt show raw", "/prompt stats")
    assert "已遮盖" in text and "已取消" in text and "sentinel" not in text
    assert "Separate observed" in text


async def test_raw_requires_separate_local_confirmation(host, monkeypatch):
    from coding_agent.cli import plugin_view

    (Path(host.workspace) / "AGENTS.md").write_text("local-rule-marker")
    args = ("/prompt show raw", host, None, None, None)
    assert "已取消" in await plugin_view.inspect_turn(*args)

    class Terminal:
        async def prompt_async(self, message):
            return next(answers)

    answers = iter(["no", "SHOW"])
    monkeypatch.setattr(plugin_view, "PromptSession", Terminal)
    monkeypatch.setattr(plugin_view.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(plugin_view.sys.stdout, "isatty", lambda: True)
    assert "local-rule-marker" not in await plugin_view.inspect_turn(*args, terminal=Terminal())
    assert "local-rule-marker" in await plugin_view.inspect_turn(*args, terminal=Terminal())
