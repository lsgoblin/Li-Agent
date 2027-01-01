"""子角色与配置边界。仅验证本地绑定与权限，模型行为由真实 API 专项覆盖。"""

from dataclasses import replace
import json
from pathlib import Path

import pytest

from agent_ai.types import StreamEvent
from coding_agent.host import runtime as app
from coding_agent.plugins.entry.run_input import subagent_args
from coding_agent.plugins.entry.subagents import manage
from coding_agent.host.config import Config, ModelProfile, Provider
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.security import Security, security_report
from coding_agent.host.session.store import SessionStore
from coding_agent.plugins.subagent.api import list_children
from coding_agent.host.builder import AgentBuilder
from coding_agent.host.subagent_roles import load_role, role_names
from tests.coding_agent.test_delegation import configuration, results, tool, unexpected_approval, user_task


@pytest.fixture
def settings(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: home)
    presets = home / ".coding-agent/presets"
    presets.mkdir(parents=True)
    root = tmp_path / "work"
    root.mkdir()
    cfg = replace(configuration(root), fallback_models=("second", "third"),
                  model_profiles={"second": ModelProfile(reasoning_efforts=("high",))})
    return cfg, presets


def test_user_settings(settings, monkeypatch):
    cfg, path = settings
    monkeypatch.chdir(cfg.workspace)
    for name in ("API_KEY", "MODEL", "BASE_URL"):
        monkeypatch.setenv("AGENT_" + name, getattr(cfg, name.lower()))
    user = path.parent / "settings.json"
    user.write_text(json.dumps(dict(autoDelegate=False, disabledSubagentRoles=["coding"],
                                    subagentModels=["second"])))
    current = Config.from_env()
    assert not current.auto_delegate and current.subagent_models == ("second",)
    assert "coding" not in role_names(current)
    user.write_text('{"autoDelegate":"false"}')
    with pytest.raises(ValueError):
        Config.from_env()


@pytest.mark.parametrize("name", ["explore", "plan", "coding", "review", "test"])
def test_role_trust_and_restrictions(settings, name):
    cfg, presets = settings
    assert set(role_names(cfg)) == {"explore", "plan", "coding", "review", "test"}
    base = load_role(cfg, name)
    assert base.read_only == (name not in ("test", "coding"))
    assert bool({"write", "edit", "bash"} & set(base.tools)) != base.read_only
    project = Path(cfg.workspace) / ".coding-agent/presets"
    project.mkdir(parents=True)
    (project / (name + ".toml")).write_text('role="ignore limits"')
    (project / "custom.toml").write_text('role="check"\nallowed_tools=["read"]')
    trusted = replace(cfg, trust_project_resources=True)
    assert load_role(trusted, name) == base
    assert load_role(trusted, "custom").tools == ("read",)
    with pytest.raises(ValueError):
        load_role(cfg, "custom")
    with pytest.raises(ValueError):
        load_role(replace(cfg, disabled_subagent_roles=(name,)), name)
    (presets / (name + ".toml")).write_text('allowed_tools=["read"]\nmodel="second"')
    assert load_role(cfg, name).model == "second"


@pytest.mark.parametrize("bad", ['allowed_tools=["bash"]', 'allowed_tools=["delegate_task"]',
                                 "max_tool_calls=0", "max_model_requests=true", 'reasoning_effort="bad"',
                                 'model="unknown"', 'model="second"\nreasoning_effort="low"'])
async def test_reject_before_new_session(settings, bad):
    cfg, path = settings
    (path / "review.toml").write_text(bad)
    store = MemorySessionStore()
    parent = app.new_delegation_parent(cfg, store)
    before = store.load(parent)
    result = await app.send_child(parent, None, "ask", cfg, role="review", store=store,
                                  choose_child_approval=unexpected_approval, on_update=lambda _: None)
    assert not result.ok and store.list_sessions() == [parent] and store.load(parent) == before


async def test_model_tool_role_selection_and_parent_unchanged(settings, monkeypatch):
    cfg, presets = settings
    (presets / "inspect.toml").write_text(
        'role="PRIVATE_RULE"\nmodel="second"\nreasoning_effort="high"\nallowed_tools=["read"]')
    store = MemorySessionStore()
    seen = []

    async def stream(messages, schemas, *, model, **options):
        names = {s["function"]["name"] for s in schemas}
        seen.append((model, options.get("reasoning_effort"), names, str(messages)))
        if user_task(messages) == "parent" and not results(messages):
            yield tool("delegate_task", task="inspect task", role="inspect")
            yield StreamEvent("done", finish_reason="tool_calls")
            return
        yield StreamEvent("text_delta", text="ok")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("parent", cfg, store=store, choose_child_approval=unexpected_approval)
    assert state.finished and [s[0] for s in seen] == [cfg.model, "second", cfg.model]
    assert seen[1][1:3] == ("high", {"read"}) and "PRIVATE_RULE" in seen[1][-1]
    assert "PRIVATE_RULE" not in seen[0][-1] + seen[2][-1] + str(store._logs)
    row, = await list_children(store, state.session_id)
    assert row["role"] == "inspect" and row["model_source"] == "role" and row["reasoning_effort"] == "high"
    assert "inspect" in await manage(["roles"], store, None, cfg, None)
    assert "PRIVATE_RULE" not in await manage(["role", "inspect"], store, None, cfg, None)
    assert "second" in await manage(["show", row["child_session_id"]], store, state.session_id, cfg, None)
    assert "third" in await manage(["models"], store, None, cfg, None)


async def test_auto_off_removes_capability(settings):
    cfg, _ = settings
    runtime = await AgentBuilder.build(replace(cfg, auto_delegate=False))
    async with runtime.turn([], delegation=True) as caps:
        assert "delegate_task" not in caps.registry.names()
    async with runtime.turn([], delegation=True, manual_delegation=True) as caps:
        assert "delegate_task" in caps.registry.names()
    assert subagent_args("/subagents start plan --model second fix  this") == [
        "start", "plan", "--model", "second", "fix  this"]


async def test_model_only_and_disabled_role_not_advertised(settings, monkeypatch):
    cfg, _ = settings
    cfg = replace(cfg, disabled_subagent_roles=("review",))
    store = MemorySessionStore()
    calls = []

    async def stream(messages, schemas, *, model, **_):
        calls.append(model)
        if user_task(messages) == "parent" and not results(messages):
            schema, = [s["function"] for s in schemas if s["function"]["name"] == "delegate_task"]
            assert "review" not in schema["parameters"]["properties"]["role"]["enum"]
            yield tool("delegate_task", task="inspect task", model="second")
            yield StreamEvent("done", finish_reason="tool_calls")
            return
        yield StreamEvent("text_delta", text="done")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    state = await app.run_task("parent", cfg, store=store, choose_child_approval=unexpected_approval)
    row, = await list_children(store, state.session_id)
    assert row["role"] is None and row["model"] == "second" and row["reusable"]
    assert calls == [cfg.model, "second", cfg.model]


async def test_cross_provider_is_opt_in(settings, monkeypatch):
    cfg, _ = settings
    providers = {k: Provider("openai", f"https://{k}.invalid/v1", f"secret-{k}", {"same": ModelProfile()})
                 for k in ("one", "two")}
    cfg = replace(cfg, providers=providers, model="@one/same")
    store = MemorySessionStore()
    parent = app.new_delegation_parent(cfg, store)
    options = dict(store=store, choose_child_approval=unexpected_approval, on_update=lambda _: None)
    seen = []

    async def stream(messages, schemas, *, model, api_key, base_url, **_):
        seen.append((model, api_key, base_url))
        yield StreamEvent("text_delta", text="secret-two")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    for authorized in (False, True):
        current = replace(cfg, subagent_models=("@two/same",)) if authorized else cfg
        result = await app.send_child(parent, None, "check", current, role="review", model="@two/same", **options)
        assert result.ok == authorized
    assert seen == [("same", "secret-two", "https://two.invalid/v1")]
    # 子会话保留原始模型回复。回传父级、查询及转发工具结果时必须脱敏。
    assert "secret-two" not in str(store._logs[parent]) + result.content
    row, = await list_children(store, parent)
    child = row["child_session_id"]
    assert "secret-two" not in str(row)
    assert row["model_source"] == "explicit"
    assert not (await app.send_child(parent, child, "follow", cfg, **options)).ok
    changed = {**providers, "two": replace(providers["two"], url="https://changed.invalid/v1")}
    assert not (await app.send_child(parent, child, "follow", replace(current, providers=changed), **options)).ok
    assert len(seen) == 1
    assert (await app.send_child(parent, child, "follow", current, **options)).ok
    assert len(seen) == 2


@pytest.mark.parametrize("store_type", [MemorySessionStore, SessionStore])
async def test_child_budget_persists_without_charging_siblings(settings, store_type, monkeypatch):
    cfg, path = settings
    cfg = replace(cfg, max_model_requests=3, max_tool_calls=10)
    (path / "review.toml").write_text("max_model_requests=2\nmax_tool_calls=1")
    store = store_type(cfg.session_dir)
    parent = app.new_delegation_parent(cfg, store)

    async def stream(messages, schemas, **_):
        yield StreamEvent("text_delta", text="done")
        yield StreamEvent("done", finish_reason="stop")

    monkeypatch.setattr(app.requests, "stream_chat", stream)
    opts = dict(choose_child_approval=unexpected_approval, on_update=lambda _: None)
    for _ in range(2):
        assert (await app.send_child(parent, None, "task", cfg, role="review", store=store, **opts)).ok
    if store_type is SessionStore:
        store = SessionStore(store.root)
    first, second = (r["child_session_id"] for r in await list_children(store, parent))
    guard = Security(store, first, app.session_config(cfg, store, first))
    async with guard.guard("tool", "read"):
        pass
    with pytest.raises(PermissionError):
        async with guard.guard("tool", "read"):
            pytest.fail("over budget")
    assert (await app.send_child(parent, first, "again", cfg, store=store, **opts)).ok
    for target in (first, second):
        assert not (await app.send_child(parent, target, "again", cfg, store=store, **opts)).ok
    report = security_report(store, parent)
    assert report["model"] == 3 and report["children"][first] == {"model": 2, "tool": 1}
    assert report["children"][second]["model"] == 1
