import json

import pytest

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.host.config import Config
from coding_agent.host.convergence import Convergence, delivery_hint


def add(messages, name, args, content, **extra):
    uid = str(len(messages))
    fn = {"name": name, "arguments": json.dumps(args)}
    messages.extend([{"role": "assistant", "tool_calls": [{"id": uid, "function": fn}]},
                     {"role": "tool", "tool_call_id": uid, "content": content, **extra}])


def test_varied_failures_warn_without_claiming_stagnation():
    messages = []
    for n in range(3):
        add(messages, "bash", {"command": str(n)}, f"工具执行失败：{n}")
    assert "比较错误" in delivery_hint(3, None, messages)
    assert "本轮还可" in delivery_hint(3, 4, messages)
    messages[-1]["approval_required"] = True
    assert delivery_hint(3, None, messages) is None
    add(messages, "read", {}, "ok")
    assert delivery_hint(4, None, messages) is None


def check(messages, item="pause", source="browser", result="pass", **extra):
    marker = json.dumps(dict(item=item, source=source, result=result, **extra))
    add(messages, "bash", {"command": f"node shot{len(messages)}.js"},
        f"exit_code=0\nshot{len(messages)}.png\nLI_CHECK {marker}\n耗时：0.10s")


def test_renamed_scripts_and_unresolved_browser_failure():
    c, history = Convergence(), []
    check(history, result="fail")
    for i in range(6):
        add(history, "write", {"path": f".li-checks/{i}.js"}, "已创建 script")
        check(history, "screenshot", "internal", digest="same")
        hint = c.update(history)
        assert bool(hint) == (i == 2)
        if hint:
            assert "内部截图" in hint and "浏览器暂停解锁" in hint
    assert not Convergence().update(history)
    add(history, "edit", {"path": "main.js"}, "已修改：main.js")
    check(history)
    assert not c.update(history)
    assert c.last_change == len(history) - 2
    for _ in range(2):
        check(history)
    assert "仍需核对" not in c.update(history)


def test_read_only_progress_and_new_task():
    c, history = Convergence(), []
    for i in range(100):
        add(history, "read", {"path": "a", "offset": i + 1}, "unchanged")
        assert not c.update(history)
    assert len(c.records) <= 64
    for i in range(4):
        check(history, digest=str(i))
        assert not c.update(history)
    history.append({"role": "user", "content": "new"})
    check(history, digest="3")
    assert not c.update(history)


def test_approval_unknown_writes_and_changed_output():
    c, history = Convergence(), []
    for _ in range(5):
        add(history, "bash", {"command": "pytest"}, "exit_code=0\nok\n耗时：1s", approval_required=True)
        assert not c.update(history)
    for i in range(8):
        add(history, "bash", {"command": "pytest"}, f"exit_code=0\n{i//2}\n耗时：1s")
        assert not c.update(history)
    add(history, "bash", {"command": "echo x > a"}, "exit_code=0\nok\n耗时：1s")
    for i in range(3):
        add(history, "bash", {"command": "pytest"}, f"exit_code=0\n3\n耗时：{i}s")
        assert bool(c.update(history)) == (i == 2)


def test_config(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for key in ("API_KEY", "MODEL", "BASE_URL"):
        monkeypatch.setenv("AGENT_" + key, "test")
    monkeypatch.setenv("AGENT_CONVERGENCE_HINTS", "true")
    assert Config.from_env().convergence_hints
    monkeypatch.setenv("AGENT_CONVERGENCE_HINTS", "maybe")
    with pytest.raises(ValueError, match="AGENT_CONVERGENCE_HINTS"):
        Config.from_env()


@pytest.mark.parametrize("mode", ["on", "off", "stop", "budget"])
async def test_real_loop_sends_hint_once_without_mutating_history(tmp_path, monkeypatch, mode):
    cfg = Config(api_key="x", base_url="test", model="test", workspace=str(tmp_path),
                 session_dir=str(tmp_path / "sessions"), convergence_hints=mode != "off", no_skills=True)
    for name in "ab":
        (tmp_path / name).write_text(name)
    sent = []
    if mode == "budget":
        policy = type(app.requests.context_policy(cfg))
        original = policy.estimate_with_source

        def estimate(self, messages, tools):
            if "运行提示：" in messages[-1]["content"]:
                return cfg.input_token_budget + 1, "test"
            return original(self, messages, tools)

        monkeypatch.setattr(policy, "estimate_with_source", estimate)

    async def stream(messages, schemas, **kwargs):
        sent.append("运行提示：" in messages[-1]["content"])
        n = len(sent)
        if n <= 9:
            path = "a" if mode == "stop" or n % 2 else "b"
            yield StreamEvent("tool_call", tool_call_id=str(n), tool_name="read", tool_args_raw=json.dumps({"path": path}))
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="交付")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("检查", cfg)
    assert state.stop_reason == ("no_progress" if mode == "stop" else "done")
    assert sum(sent) == (1 if mode == "on" else 0)
    assert "运行提示：" not in str(state.messages)


@pytest.mark.parametrize("limit,expected", [(None, [16]), (18, [15, 16, 17])])
async def test_delivery_hint_on_tool_view_only(tmp_path, monkeypatch, limit, expected):
    cfg = Config(api_key="x", base_url="test", model="test", workspace=str(tmp_path),
                 session_dir=str(tmp_path / "sessions"), max_steps=limit, no_skills=True)
    seen = []
    for path in ("a", "b"):
        (tmp_path / path).write_text(path)

    async def stream(messages, schemas, **kwargs):
        used = len(seen)
        seen.append("本轮" in messages[-1]["content"])
        if used < 17:
            raw = json.dumps({"path": "a" if used % 2 else "b"})
            yield StreamEvent("tool_call", tool_call_id=str(used), tool_name="read", tool_args_raw=raw)
            yield StreamEvent("done", finish_reason="tool_calls")
        else:
            yield StreamEvent("text_delta", text="done")
            yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("检查", cfg)
    assert state.finished and "本轮" not in str(state.messages)
    assert [i for i, sent in enumerate(seen) if sent] == expected


def test_condition_and_source_isolation():
    c, history = Convergence(), []
    check(history, result="fail", condition="mobile")
    for i in range(3):
        check(history, condition="desktop")
    assert "仍需核对：浏览器暂停解锁" in c.update(history)
    check(history, condition="mobile")
    for i in range(3):
        check(history, item="place")
    assert "仍需核对" not in c.update(history)
