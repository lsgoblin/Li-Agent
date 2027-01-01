import subprocess
from types import SimpleNamespace

import pytest

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.plugins.entry import terminal as chat_cli
from coding_agent.plugins.entry import clipboard_text
from coding_agent.host.config import Config
from coding_agent.host.session.export import export_text
from coding_agent.host.session.store import SessionStore


def config_for(workspace):
    return Config(api_key="config-secret", base_url="http://127.0.0.1:1",
                  model="synthetic", session_dir=str(workspace / "sessions"),
                  workspace=str(workspace), no_skills=True)


def script(monkeypatch, *commands):
    inputs = iter(commands)

    class Input:
        async def prompt_async(self, **kwargs):
            return next(inputs)

    monkeypatch.setattr(chat_cli, "new_prompt", Input)


async def test_persisted_preview_and_copy_match_redacted_html_export(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_API_KEY", "process-secret")
    (tmp_path / ".env").write_text("AGENT_API_KEY=file-secret\n", encoding="utf-8")
    config = config_for(tmp_path)
    store = SessionStore(config.session_dir)
    sid = store.new_session("中文 <script>alert(1)</script>", workspace=tmp_path)
    state = store.load(sid)
    state.messages.append({"role": "assistant", "content":
                           "输出 config-secret process-secret file-secret sk-synthetic123 [bold] :smile: \x1b[0m",
                           "reasoning_content": "private reasoning fixture"})
    state.step, state.finished, state.stop_reason = 1, True, "done"
    store.append_step(sid, state)
    original = (store.root / f"{sid}.jsonl").read_bytes()
    target = tmp_path / "export.html"
    store.export(sid, target, secrets=(config.api_key, *Config.export_secrets_from_env()))
    expected = export_text(target.read_text(encoding="utf-8")).replace("\x1b", r"\x1b")
    assert "中文 <script>alert(1)</script>" in expected
    assert "[REDACTED]" in expected and "[bold] :smile:" in expected

    preview_calls, clipboard_calls = [], []
    fail_preview = True
    print_now = chat_cli.console.print

    def visible(*args, **kwargs):
        nonlocal fail_preview
        if kwargs.get("soft_wrap") and args and isinstance(args[0], str) and "session_id" in args[0]:
            if fail_preview:
                fail_preview = False
                raise OSError("合成预览显示失败")
            preview_calls.append(args[0])
        print_now(*args, **kwargs)

    def copy(text):
        clipboard_calls.append(text)
        if len(clipboard_calls) == 1:
            raise ValueError("合成剪贴板失败")

    async def forbidden_model(*args, **kwargs):
        pytest.fail("本地分享不应请求模型")
        yield  # pragma: no cover

    monkeypatch.setattr(chat_cli.console, "print", visible)
    monkeypatch.setattr(chat_cli, "copy_text", copy)
    monkeypatch.setattr(app.requests, "stream_chat", forbidden_model)
    script(monkeypatch, "/share copy", "/share extra", "/share", "/share copy", "/share", "/new", "/share copy",
           f"/open {sid}", "/share", "/share copy", "/share copy", "/share copy", "/exit")

    await chat_cli.chat(config, session_id=sid)

    output = capsys.readouterr().out
    assert output.count("请先用 /share 预览当前会话") == 4
    assert "合成预览显示失败" in output and "合成剪贴板失败" in output
    assert output.count("已将预览文本复制到剪贴板") == 1
    assert "\x1b" not in output and r"\x1b[0m" in output and "用法：/share 或 /share copy" in output
    for secret in ("config-secret", "process-secret", "file-secret", "sk-synthetic123", "private reasoning fixture"):
        assert secret not in output and secret not in expected
    assert preview_calls == clipboard_calls == [expected, expected]
    assert (store.root / f"{sid}.jsonl").read_bytes() == original


async def test_share_new_temporary_chat_uses_only_local_transient_state(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("coding_agent.host.prompt.Path.home", lambda: tmp_path / "empty-home")
    config = config_for(tmp_path)
    requests, copies = [], []

    async def model(messages, schemas, **kwargs):
        requests.append(messages)
        yield StreamEvent("text_delta", text="临时合成回复")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", model)
    monkeypatch.setattr(chat_cli, "copy_text", copies.append)
    script(monkeypatch, "/share", "临时合成问题", "/share", "/share copy", "/exit")
    await chat_cli.chat(config, temporary=True)

    [text] = copies
    assert len(requests) == 1
    assert "临时合成问题" in text and "临时合成回复" in text
    assert "尚未提交任务" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == []


def test_clipboard_writes_only_explicit_utf8_text_and_reports_failure(monkeypatch):
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        if len(calls) == 2:
            raise subprocess.CalledProcessError(1, args, stderr=b"private output")

    monkeypatch.setattr(clipboard_text, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(clipboard_text.subprocess, "run", run)
    text = "会话 [REDACTED]\n$env:EXAMPLE\n"
    clipboard_text.copy_text(text)
    args, options = calls[0]
    assert args[0] == "powershell" and "-STA" in args and text not in args
    assert options["input"] == text.encode("utf-8") and options["check"] and options["timeout"] == 10

    with pytest.raises(ValueError, match="无法写入剪贴板") as error:
        clipboard_text.copy_text(text)
    assert "private output" not in str(error.value)
    monkeypatch.setattr(clipboard_text, "os", SimpleNamespace(name="posix"))
    with pytest.raises(ValueError, match="手动复制"):
        clipboard_text.copy_text(text)
    assert len(calls) == 2
