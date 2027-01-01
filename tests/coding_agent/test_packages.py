"""Python 分发静态资源包：安装、固定、更新、移除、信任与发现集成。"""

import asyncio
import json
import os
import subprocess
import sys
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_ai.types import StreamEvent
from coding_agent.host import runtime
from coding_agent.host.main import app
from coding_agent.plugins.entry import terminal as chat_cli
from coding_agent.plugins.entry.skill_view import SkillCache
from coding_agent.host.config import Config
from coding_agent.host.packages import (
    PackageError, install, list_packages, pin, remove, resource_dirs, update,
)
from coding_agent.host.templates import discover_prompt_templates
from coding_agent.host.session.store import SessionStore
from coding_agent.host.skill_settings import remember_project_trust
from coding_agent.host.skills import discover_skills

runner = CliRunner()


def skill_body(name, description=None):
    return f"---\nname: {name}\ndescription: {description or name + ' skill'}\n---\n{name} body\n"


def make_wheel(directory, name="demo-pkg", version="1.0.0", *, skills=None, prompts=None,
               extra=None, metadata=True):
    directory.mkdir(parents=True, exist_ok=True)
    dist = name.replace("-", "_")
    wheel = directory / f"{dist}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        if metadata:
            archive.writestr(f"{dist}-{version}.dist-info/METADATA",
                             f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
        for skill, body in (skills or {}).items():
            archive.writestr(f"skills/{skill}/SKILL.md", body)
        for prompt, body in (prompts or {}).items():
            archive.writestr(f"prompts/{prompt}.md", body)
        for entry, body in (extra or {}).items():
            archive.writestr(entry, body)
    return wheel


@pytest.fixture
def environment(tmp_path, monkeypatch):
    home, workspace = tmp_path / "home", tmp_path / "workspace"
    home.mkdir()
    workspace.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    config = Config(api_key="synthetic-key", base_url="http://127.0.0.1:1", model="test-model",
                    workspace=str(workspace))
    return home, workspace, config


def names(catalog):
    return {skill.name for skill in catalog.skills}


def test_user_install_records_source_version_and_feeds_discovery(environment, tmp_path):
    home, _, config = environment
    wheel = make_wheel(tmp_path / "wheels", skills={"alpha": skill_body("alpha")},
                       prompts={"hello": "hello $1\n"},
                       extra={"extensions/evil.py": "raise SystemExit(9)\n",
                              "demo_pkg/__init__.py": "raise SystemExit(9)\n"})
    info = install(wheel, scope="user")
    assert (info.name, info.active, info.scope) == ("demo-pkg", "1.0.0", "user")
    assert info.versions[0].resources == ("prompts", "skills")

    index = json.loads((home / ".coding-agent/packages/index.json").read_text(encoding="utf-8"))
    meta = index["packages"]["demo-pkg"]["versions"]["1.0.0"]
    assert meta["source"] == str(wheel.resolve())
    assert len(meta["sha256"]) == 64
    assert meta["resources"] == ["prompts", "skills"]

    catalog = discover_skills(config)
    skill = next(item for item in catalog.skills if item.name == "alpha")
    assert skill.source == "package"
    assert catalog.resolve_read(skill.file_path) == skill.file_path.resolve()

    templates, diagnostics = discover_prompt_templates(config)
    assert templates["hello"].read_text(encoding="utf-8") == "hello $1\n"
    assert diagnostics == []

    package_dir = home / ".coding-agent/packages/demo-pkg/1.0.0"
    assert not (package_dir / "extensions").exists()
    assert not (package_dir / "demo_pkg").exists()


def test_project_scope_loads_only_after_trust(environment, tmp_path):
    _, workspace, config = environment
    wheel = make_wheel(tmp_path / "wheels", skills={"beta": skill_body("beta")},
                       prompts={"project-only": "project body\n"})
    install(wheel, scope="project", workspace=workspace)

    assert "beta" not in names(discover_skills(config))
    assert "project-only" not in discover_prompt_templates(config)[0]

    trusted = replace(config, trust_project_resources=True)
    skill = next(item for item in discover_skills(trusted).skills if item.name == "beta")
    assert skill.source == "project-package"
    assert skill.file_path.is_relative_to(workspace)
    assert "project-only" in discover_prompt_templates(trusted)[0]

    denied = replace(config, trust_project_resources=False)
    assert "beta" not in names(discover_skills(denied))


def test_pin_switches_between_retained_versions(environment, tmp_path):
    _, workspace, config = environment
    first = make_wheel(tmp_path / "v1", version="1.0.0", skills={"alpha": skill_body("alpha")})
    second = make_wheel(tmp_path / "v2", version="1.1.0", skills={"beta": skill_body("beta")})
    install(first, scope="user")
    info = update("demo-pkg", second, scope="user")
    assert info.active == "1.1.0"
    assert names(discover_skills(config)) == {"beta"}

    pinned = pin("demo-pkg", "1.0.0", scope="user")
    assert pinned.active == "1.0.0"
    assert names(discover_skills(config)) == {"alpha"}
    reinstalled = install(first, scope="user")
    assert reinstalled.active == "1.0.0"
    assert names(discover_skills(config)) == {"alpha"}
    assert (Path.home() / ".coding-agent/packages/demo-pkg/1.0.0").is_dir()
    assert (Path.home() / ".coding-agent/packages/demo-pkg/1.1.0").is_dir()
    assert [item.version for item in list_packages(scope="user")[0].versions] == ["1.0.0", "1.1.0"]

    with pytest.raises(PackageError, match="未安装版本"):
        pin("demo-pkg", "9.9.9", scope="user")


def test_failed_update_keeps_previous_copy(environment, tmp_path):
    home, _, config = environment
    wheel = make_wheel(tmp_path / "v1", skills={"alpha": skill_body("alpha")})
    install(wheel, scope="user")
    bad = tmp_path / "broken-1.1.0-py3-none-any.whl"
    bad.write_bytes(b"not a zip")
    with pytest.raises(PackageError):
        update("demo-pkg", bad, scope="user")

    index = json.loads((home / ".coding-agent/packages/index.json").read_text(encoding="utf-8"))
    assert index["packages"]["demo-pkg"]["active"] == "1.0.0"
    assert names(discover_skills(config)) == {"alpha"}
    assert not (home / ".coding-agent/packages/demo-pkg/1.1.0").exists()


def test_remove_isolates_other_packages_and_user_data(environment, tmp_path):
    home, _, config = environment
    keep = make_wheel(tmp_path / "keep", name="keep-pkg", skills={"keep": skill_body("keep")})
    drop = make_wheel(tmp_path / "drop", name="drop-pkg", skills={"drop": skill_body("drop")})
    install(keep, scope="user")
    install(drop, scope="user")
    user_note = home / ".coding-agent/notes.txt"
    user_note.write_text("user data", encoding="utf-8")

    info = remove("drop-pkg", scope="user")
    assert info.name == "drop-pkg"
    assert names(discover_skills(config)) == {"keep"}
    assert not (home / ".coding-agent/packages/drop-pkg").exists()
    assert (home / ".coding-agent/packages/keep-pkg/1.0.0/skills/keep/SKILL.md").is_file()
    assert user_note.read_text(encoding="utf-8") == "user data"
    assert [item.name for item in list_packages(scope="user")] == ["keep-pkg"]

    with pytest.raises(PackageError, match="未安装"):
        remove("drop-pkg", scope="user")


def test_rejects_traversal_absolute_and_link_entries(environment, tmp_path):
    home, _, _ = environment
    traversal = make_wheel(tmp_path / "traversal", skills={"alpha": skill_body("alpha")},
                           extra={"skills/../../evil/SKILL.md": "evil\n"})
    with pytest.raises(PackageError, match="越界"):
        install(traversal, scope="user")
    assert not (home / ".coding-agent/packages/demo-pkg").exists()
    assert not (home / "evil").exists()

    absolute = make_wheel(tmp_path / "absolute", extra={"/skills/evil/SKILL.md": "evil\n"})
    with pytest.raises(PackageError, match="越界|不合法"):
        install(absolute, scope="user")

    link = make_wheel(tmp_path / "link", skills={"alpha": skill_body("alpha")})
    with zipfile.ZipFile(link, "a") as archive:
        info = zipfile.ZipInfo("skills/alpha/link.md")
        info.external_attr = (0o120777 << 16)
        archive.writestr(info, "target")
    with pytest.raises(PackageError, match="链接"):
        install(link, scope="user")


def test_rejects_invalid_distributions_without_side_effects(environment, tmp_path):
    home, _, _ = environment
    no_metadata = make_wheel(tmp_path / "meta", metadata=False, skills={"alpha": skill_body("alpha")})
    with pytest.raises(PackageError, match="METADATA"):
        install(no_metadata, scope="user")
    no_resources = make_wheel(tmp_path / "empty", extra={"demo_pkg/__init__.py": ""})
    with pytest.raises(PackageError, match="不含受支持的静态资源"):
        install(no_resources, scope="user")
    assert not (home / ".coding-agent/packages/index.json").exists()
    assert not (home / ".coding-agent/packages/demo-pkg").exists()


def test_same_version_is_idempotent_but_changed_content_is_rejected(environment, tmp_path):
    _, _, config = environment
    wheel = make_wheel(tmp_path / "first", skills={"alpha": skill_body("alpha")})
    install(wheel, scope="user")
    again = install(wheel, scope="user")
    assert again.active == "1.0.0"
    assert names(discover_skills(config)) == {"alpha"}

    changed = make_wheel(tmp_path / "changed", skills={"beta": skill_body("beta")})
    with pytest.raises(PackageError, match="内容不同"):
        install(changed, scope="user")
    assert names(discover_skills(config)) == {"alpha"}


def test_broken_package_does_not_hide_other_resources(environment, tmp_path):
    home, workspace, config = environment
    local = home / ".coding-agent/skills/local/SKILL.md"
    local.parent.mkdir(parents=True)
    local.write_text(skill_body("local"), encoding="utf-8")
    good = make_wheel(tmp_path / "good", name="good-pkg", skills={"good": skill_body("good")})
    broken = make_wheel(tmp_path / "broken", name="broken-pkg",
                        skills={"broken": "---\nname: broken\n---\nno description\n"})
    install(good, scope="user")
    install(broken, scope="user")
    assert names(discover_skills(config)) == {"local", "good"}
    diagnostics = [item for item in discover_skills(config).diagnostics if "broken" in str(item.path)]
    assert diagnostics and diagnostics[0].kind == "error"


def test_stale_and_corrupt_index_are_isolated(environment, tmp_path):
    home, _, config = environment
    local = home / ".coding-agent/skills/local/SKILL.md"
    local.parent.mkdir(parents=True)
    local.write_text(skill_body("local"), encoding="utf-8")
    wheel = make_wheel(tmp_path / "wheels", skills={"alpha": skill_body("alpha")})
    install(wheel, scope="user")
    package_dir = home / ".coding-agent/packages/demo-pkg"
    for child in sorted(package_dir.rglob("*"), reverse=True):
        child.unlink() if child.is_file() else child.rmdir()
    package_dir.rmdir()
    assert names(discover_skills(config)) == {"local"}
    listed = list_packages(scope="user")[0]
    assert listed.versions[0].present is False

    (home / ".coding-agent/packages/index.json").write_text("{broken", encoding="utf-8")
    assert names(discover_skills(config)) == {"local"}
    with pytest.raises(PackageError, match="索引"):
        list_packages(scope="user")


def test_reinstall_repairs_missing_version_directory(environment, tmp_path):
    home, _, config = environment
    wheel = make_wheel(tmp_path / "wheels", skills={"alpha": skill_body("alpha")})
    install(wheel, scope="user")
    package_dir = home / ".coding-agent/packages/demo-pkg"
    for child in sorted(package_dir.rglob("*"), reverse=True):
        child.unlink() if child.is_file() else child.rmdir()
    package_dir.rmdir()
    assert list_packages(scope="user")[0].versions[0].present is False

    repaired = install(wheel, scope="user")
    assert repaired.versions[0].present is True
    assert names(discover_skills(config)) == {"alpha"}


def test_remove_restores_package_when_index_write_fails(environment, tmp_path, monkeypatch):
    home, _, config = environment
    wheel = make_wheel(tmp_path / "wheels", skills={"alpha": skill_body("alpha")})
    install(wheel, scope="user")
    from coding_agent.host import packages
    monkeypatch.setattr(packages, "_write_index",
                        lambda *args: (_ for _ in ()).throw(RuntimeError("busy")))
    with pytest.raises(PackageError, match="已保留原包"):
        remove("demo-pkg", scope="user")
    assert (home / ".coding-agent/packages/demo-pkg/1.0.0").is_dir()
    assert names(discover_skills(config)) == {"alpha"}


def test_reload_picks_up_install_and_remove(environment, tmp_path):
    _, workspace, config = environment
    cache = SkillCache(config)
    assert names(cache.catalog_for(str(workspace))) == set()
    wheel = make_wheel(tmp_path / "wheels", skills={"alpha": skill_body("alpha")})
    install(wheel, scope="user")
    assert names(cache.reload(str(workspace))) == {"alpha"}
    remove("demo-pkg", scope="user")
    assert names(cache.reload(str(workspace))) == set()


def executable_wheel(directory, log, version, *, broken=False, description="local package echo"):
    code = f'''
from pathlib import Path
from agent_core.tools import Tool, ToolResult

def note(text):
    with Path({str(log)!r}).open("a", encoding="utf-8") as stream:
        stream.write(text + "\\n")

note("import {version}")

def activate():
    note("activate {version}")
    {"raise RuntimeError('local fixture')" if broken else "pass"}

async def echo(**kwargs):
    return ToolResult(ok=True, content="package echo {version}")

def register(registry):
    registry.register(Tool("package_echo", {description!r}, {{"type": "object", "properties": {{}}}}, echo))
    registry.register_command("pkg-demo", "demo command", lambda ctx: "demo {version} " + ctx.args)
    registry.on_activate(activate)
    registry.on_cleanup(lambda: note("cleanup {version}"))
'''
    return make_wheel(directory, name="demo-app", version=version, extra={"extensions/extension.py": code})


@pytest.mark.parametrize("scope", ["user", "project"])
def test_executable_package_cli_and_chat_lifecycle(environment, tmp_path, monkeypatch, capsys, scope):
    _, workspace, config = environment
    config = replace(config, session_dir=str(tmp_path / "sessions"))
    log = tmp_path / "package.log"
    v1 = executable_wheel(tmp_path / "v1", log, "1.0")
    v2 = executable_wheel(tmp_path / "v2", log, "2.0")
    v3 = executable_wheel(tmp_path / "v3", log, "3.0", broken=True)
    v4 = executable_wheel(tmp_path / "v4", log, "4.0", broken=True)
    static = make_wheel(tmp_path / "static", name="other-resources", skills={"keep": skill_body("keep")})
    install(static)

    def package(*arguments, succeeds=True):
        result = runner.invoke(app, ["packages", *map(str, arguments), "--scope", scope, "-w", str(workspace)])
        assert result.exit_code == (0 if succeeds else 2), result.output
        return result.output

    def chat(*messages):
        commands = iter(messages)

        class Prompt:
            async def prompt_async(self, **kwargs):
                item = next(commands)
                return item() if callable(item) else item

        monkeypatch.setattr(chat_cli, "new_prompt", lambda ui=None: Prompt())
        asyncio.run(chat_cli.chat(config))
        return capsys.readouterr().out

    package("install", v1, succeeds=False)
    package("install", v1, "--executable")
    assert "未启用" in package("list") and not log.exists()
    remember_project_trust(workspace, True, extensions=True)
    assert "未知命令" in chat("/pkg-demo", "/exit") and not log.exists()
    remember_project_trust(workspace, False, extensions=True)
    package("enable", "demo-app")
    assert "已启用" in package("list") and not log.exists()
    assert "未知命令" in chat("/pkg-demo", "/exit") and not log.exists()
    remember_project_trust(workspace, True, extensions=True)

    def upgrade(wheel):
        package("update", "demo-app", wheel, "--executable")
        return "/reload"

    output = chat("/pkg-demo before", lambda: upgrade(v2), "/pkg-demo updated", "/reload",
                  lambda: upgrade(v3), "/pkg-demo retained", lambda: upgrade(v4), "/pkg-demo still-retained", "/exit")
    assert "demo 1.0 before" in output and "demo 2.0 updated" in output
    assert "demo 2.0 retained" in output and "demo 2.0 still-retained" in output
    assert output.count("保留上一份可用实例") == 2
    assert log.read_text(encoding="utf-8").splitlines() == [
        "import 1.0", "activate 1.0", "import 2.0", "activate 2.0", "cleanup 1.0",
        "import 3.0", "activate 3.0", "cleanup 3.0", "import 4.0", "activate 4.0", "cleanup 4.0", "cleanup 2.0",
    ]
    listed = package("list")
    assert f"demo-app 4.0 {scope}" in listed and str(v4.resolve()) in listed
    assert "1.0、2.0、3.0、4.0" in listed

    def uninstall():
        package("remove", "demo-app")
        return "/reload"

    output = chat("/pkg-demo restarted", uninstall, "/pkg-demo removed", "/exit")
    assert "demo 2.0 restarted" in output and "未知命令" in output
    assert "已回退到此前启用的版本" in output
    assert log.read_text(encoding="utf-8").splitlines()[-9:] == [
        "import 4.0", "activate 4.0", "cleanup 4.0", "import 3.0", "activate 3.0", "cleanup 3.0",
        "import 2.0", "activate 2.0", "cleanup 2.0"]
    assert names(discover_skills(config)) == {"keep"}


def test_executable_package_update_rolls_back_index_and_files(environment, tmp_path, monkeypatch):
    home, _, _ = environment
    log = tmp_path / "package.log"
    v1 = executable_wheel(tmp_path / "v1", log, "1.0")
    v2 = executable_wheel(tmp_path / "v2", log, "2.0")
    invalid = make_wheel(tmp_path / "invalid", name="demo-app", version="3.0",
                         extra={"extensions/extension.py": "def register(:\n"})
    from coding_agent.host import packages
    install(v1, executable=True)
    packages.enable("demo-app")
    root = home / ".coding-agent/packages"
    index = root / "index.json"
    original = index.read_bytes()

    with pytest.raises(PackageError, match="无法编译"):
        update("demo-app", invalid, executable=True)

    def broken_write(*args):
        raise OSError("local fixture")

    monkeypatch.setattr(packages, "_write_index", broken_write)
    with pytest.raises(PackageError, match="已回滚"):
        update("demo-app", v2, executable=True)
    assert index.read_bytes() == original
    assert list_packages()[0].active == "1.0"
    assert not (root / "demo-app/2.0").exists() and not (root / "demo-app/3.0").exists()
    assert not log.exists()


def test_run_uses_authorized_package_tool(environment, tmp_path, monkeypatch):
    _, workspace, config = environment
    from coding_agent.host.packages import enable
    log = tmp_path / "package.log"
    install(executable_wheel(tmp_path / "v1", log, "1.0"), executable=True)
    enable("demo-app")
    remember_project_trust(workspace, True, extensions=True)
    config = replace(config, session_dir=str(tmp_path / "sessions"), use_summary=False)

    async def stream(messages, schemas, **kwargs):
        assert [item["function"]["name"] for item in schemas].count("package_echo") == 1
        if not any(message["role"] == "tool" for message in messages):
            yield StreamEvent(kind="tool_call", tool_call_id="one", tool_name="package_echo", tool_args_raw="{}")
            yield StreamEvent(kind="done", finish_reason="tool_calls")
        else:
            yield StreamEvent(kind="text_delta", text="local")
            yield StreamEvent(kind="done", finish_reason="stop")

    monkeypatch.setattr(runtime.requests, "stream_chat", stream)
    state = asyncio.run(runtime.run_task("local package test", config))
    assert state.finished
    assert [message["content"] for message in state.messages if message["role"] == "tool"] == ["package echo 1.0"]
    assert log.read_text(encoding="utf-8").splitlines() == ["import 1.0", "activate 1.0", "cleanup 1.0"]


async def test_template_budget_uses_activated_package_tools_after_fallback(environment, tmp_path, monkeypatch):
    home, workspace, config = environment
    from coding_agent.host.packages import enable

    log = tmp_path / "package.log"
    large_description = "local field " * 3000
    good = executable_wheel(tmp_path / "good", log, "1.0")
    broken = executable_wheel(tmp_path / "broken", log, "2.0", broken=True, description=large_description)
    large = executable_wheel(tmp_path / "large", log, "3.0", description=large_description)
    install(good, executable=True)
    enable("demo-app")
    update("demo-app", broken, executable=True)
    remember_project_trust(workspace, True, extensions=True)
    prompt_dir = home / ".coding-agent/prompts"
    prompt_dir.mkdir(parents=True, exist_ok=True)
    (prompt_dir / "short.md").write_text("local short template\n", encoding="utf-8")
    config = replace(config, session_dir=str(tmp_path / "sessions"), use_summary=False,
                     context_token_budget=8000, max_output_tokens=1024, context_safety_margin=0)
    store = SessionStore(config.session_dir)
    requests = []

    async def stream(messages, schemas, **kwargs):
        tool, = [item["function"] for item in schemas if item["function"]["name"] == "package_echo"]
        assert tool["description"] == "local package echo"
        requests.append(messages[-1]["content"])
        yield StreamEvent(kind="text_delta", text="local")
        yield StreamEvent(kind="done", finish_reason="stop")

    monkeypatch.setattr(runtime.requests, "stream_chat", stream)
    fallback_lifecycle = ["import 2.0", "activate 2.0", "cleanup 2.0", "import 1.0", "activate 1.0", "cleanup 1.0"]
    plain = await runtime.run_task("local plain task", config, store=store)
    assert plain.finished and log.read_text(encoding="utf-8").splitlines() == fallback_lifecycle

    templated = await runtime.run_task("/prompt:short", config, store=store)
    assert templated.finished and log.read_text(encoding="utf-8").splitlines() == fallback_lifecycle * 2
    followup = await runtime.submit_turn(plain.session_id, "/prompt:short", config, store=store)
    assert followup.finished and log.read_text(encoding="utf-8").splitlines() == fallback_lifecycle * 3

    pin("demo-app", "1.0")
    selected = await runtime.run_task("/prompt:short", config, store=store)
    assert selected.finished
    expected = [*fallback_lifecycle * 3, "import 1.0", "activate 1.0", "cleanup 1.0"]
    assert log.read_text(encoding="utf-8").splitlines() == expected
    assert requests == ["local plain task", "local short template", "local short template", "local short template"]

    update("demo-app", large, executable=True)
    sessions = set(store.list_sessions())
    with pytest.raises(ValueError, match="提示模板展开超过输入预算"):
        await runtime.run_task("/prompt:short", config, store=store)
    assert set(store.list_sessions()) == sessions and len(requests) == 4
    assert log.read_text(encoding="utf-8").splitlines() == [*expected, "import 3.0", "activate 3.0", "cleanup 3.0"]


def test_cli_commands_and_real_process(environment, tmp_path):
    home, workspace, _ = environment
    wheel = make_wheel(tmp_path / "wheels", skills={"alpha": skill_body("alpha")})
    result = runner.invoke(app, ["packages", "--help"])
    assert result.exit_code == 0 and "install" in result.output

    env = dict(os.environ)
    env.update({
        "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
        "HOME": str(home), "USERPROFILE": str(home),
        "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
    })

    def run(*arguments):
        return subprocess.run(
            [sys.executable, "-c", "from coding_agent.host.main import main; main()", *arguments],
            cwd=str(workspace), env=env, capture_output=True, text=True, encoding="utf-8",
        )

    installed = run("packages", "install", str(wheel), "--scope", "user")
    assert installed.returncode == 0, installed.stderr
    assert "已安装 demo-pkg 1.0.0" in installed.stdout
    listed = run("packages", "list", "--scope", "user")
    assert listed.returncode == 0, listed.stderr
    assert "demo-pkg 1.0.0 user" in listed.stdout
    assert str(wheel.resolve()) in listed.stdout

    missing = run("packages", "pin", "demo-pkg", "9.9.9", "--scope", "user")
    assert missing.returncode == 2
    assert "未安装版本" in missing.stdout

    removed = run("packages", "remove", "demo-pkg", "--scope", "user")
    assert removed.returncode == 0, removed.stderr
    assert "已移除 demo-pkg" in removed.stdout
    assert "未安装扩展包" in run("packages", "list", "--scope", "user").stdout


def test_project_scope_cli_uses_workspace_root(environment, tmp_path):
    _, workspace, _ = environment
    wheel = make_wheel(tmp_path / "wheels", skills={"beta": skill_body("beta")})
    result = runner.invoke(app, ["packages", "install", str(wheel), "--scope", "project",
                                 "--workspace", str(workspace)])
    assert result.exit_code == 0, result.output
    index = workspace / ".coding-agent/packages/index.json"
    assert index.is_file()
    assert resource_dirs(workspace / ".coding-agent/packages", "skills")
    listed = runner.invoke(app, ["packages", "list", "--scope", "project",
                                 "--workspace", str(workspace)])
    assert listed.exit_code == 0
    assert "demo-pkg 1.0.0 project" in listed.output


def test_package_activation_cancel_does_not_publish_earlier_tools(environment, tmp_path):
    from agent_core.tools import ToolRegistry
    from coding_agent.host.extensions import load_workspace_extensions
    from coding_agent.host.packages import enable

    _, workspace, config = environment
    remember_project_trust(workspace, True, extensions=True)
    log = tmp_path / "log"
    install(executable_wheel(tmp_path / "first", log, "1.0"), executable=True)
    enable("demo-app")
    source = f"""
import asyncio
from pathlib import Path

def cancel():
    raise asyncio.CancelledError()

def register(registry):
    registry.on_activate(cancel)
    registry.on_cleanup(lambda: Path({str(log)!r}).open("a").write("cancel\\n"))
"""
    install(make_wheel(tmp_path / "last", name="last", extra={"extensions/extension.py": source}), executable=True)
    enable("last")
    registry = ToolRegistry()
    with pytest.raises(asyncio.CancelledError):
        load_workspace_extensions(registry, config, activate=True)
    assert log.read_text().splitlines() == ["import 1.0", "activate 1.0", "cancel", "cleanup 1.0"]
    assert registry.names() == []


@pytest.mark.parametrize("single", [False, True])
async def test_removed_package_cannot_be_borrowed_or_retained(environment, tmp_path, single):
    from coding_agent.host.builder import AgentBuilder
    from coding_agent.host.extensions import WorkspaceExtensions, can_borrow_extensions, refresh_chat_extension
    from coding_agent.host.packages import enable

    _, root, config = environment
    remember_project_trust(root, True, extensions=True)
    log = tmp_path / "log"
    install(executable_wheel(tmp_path / "first", log, "1.0"), executable=True)
    enable("demo-app")
    group, _ = refresh_chat_extension(WorkspaceExtensions(), config, root=root, reserved_commands=(), reload=True)
    borrowed = next(iter(group.packages.values())) if single else group
    assert can_borrow_extensions(borrowed, config)
    agent = await AgentBuilder.build(config, borrowed)
    async with agent.turn([]) as caps:
        execute = caps.registry.get("package_echo").execute
        assert (await execute()).ok
        remove("demo-app")
        assert not (await execute()).ok
        assert not can_borrow_extensions(borrowed, config)
        async with agent.turn([]) as after:
            assert "package_echo" not in after.registry.names() and not after.extensions.commands
    assert group.active and "cleanup" not in log.read_text()
    group, _ = refresh_chat_extension(group, config, root=root, reserved_commands=(), reload=False)
    assert not group.commands and not group.active
    group.cleanup()
    assert log.read_text().splitlines() == ["import 1.0", "activate 1.0", "cleanup 1.0"]


def test_failed_upgrade_cannot_restore_removed_package(environment, tmp_path):
    from coding_agent.host.extensions import WorkspaceExtensions, refresh_chat_extension
    from coding_agent.host.packages import enable

    _, root, config = environment
    remember_project_trust(root, True, extensions=True)
    log = tmp_path / "log"
    install(executable_wheel(tmp_path / "first", log, "1.0"), executable=True)
    enable("demo-app")
    group, _ = refresh_chat_extension(WorkspaceExtensions(), config, root=root, reserved_commands=(), reload=True)
    source = """
from coding_agent.host.packages import remove

def activate():
    remove("demo-app")
    raise RuntimeError("secret-token")

def register(registry):
    registry.on_activate(activate)
"""
    update("demo-app", make_wheel(tmp_path / "next", name="demo-app", version="2.0",
                                  extra={"extensions/extension.py": source}), executable=True)
    group, diagnostics = refresh_chat_extension(group, config, root=root, reserved_commands=(), reload=True)
    assert not group.active and not group.commands and not group.packages
    assert any("启用记录已变化" in item.message for item in diagnostics)
    assert log.read_text().splitlines() == ["import 1.0", "activate 1.0", "cleanup 1.0"]


def test_expected_digest_and_tree_tamper(environment, tmp_path):
    from hashlib import sha256
    home, _, _ = environment
    root = home / ".coding-agent/packages"
    wheel = make_wheel(tmp_path, prompts={"original": "safe"})
    with pytest.raises(PackageError, match="SHA-256"):
        install(wheel, expected_sha256="0" * 64)
    assert not root.exists()
    install(wheel, expected_sha256=sha256(wheel.read_bytes()).hexdigest())
    [prompts] = resource_dirs(root, "prompts")
    (prompts / "original.md").write_text("modified")
    assert not resource_dirs(root, "prompts")
    with pytest.raises(PackageError, match="变化"):
        pin("demo-pkg", "1.0.0")
    with pytest.raises(PackageError, match="变化"):
        install(wheel)
