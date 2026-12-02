"""Python 分发静态资源包：安装、固定、更新、移除、信任与发现集成。"""

import json
import os
import subprocess
import sys
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from coding_agent.cli.main import app
from coding_agent.cli.skill_view import SkillCache
from coding_agent.config import Config
from coding_agent.core.packages import (
    PackageError, install, list_packages, pin, remove, resource_dirs, update,
)
from coding_agent.core.prompt_templates import discover_prompt_templates
from coding_agent.core.skills import discover_skills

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
    from coding_agent.core import packages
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
            [sys.executable, "-c", "from coding_agent.cli.main import main; main()", *arguments],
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
