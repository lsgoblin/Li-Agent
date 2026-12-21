from coding_agent.core.safety import Decision, SafetyPolicy

import pytest

def test_check_path_limits_access_to_workspace(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    policy = SafetyPolicy(workspace_root=str(workspace))

    # 工作区内的相对路径。
    assert policy.check_path("src/main.py") == Decision.ALLOW

    # 工作区内的绝对路径。
    inside = workspace / "README.md"
    assert policy.check_path(str(inside)) == Decision.ALLOW
    print("继续执行")
    # 通过 .. 尝试访问工作区外。
    assert policy.check_path("../outside.txt") == Decision.DENY

    # 直接指定工作区外的绝对路径。
    outside = tmp_path / "outside.txt"
    assert policy.check_path(str(outside)) == Decision.DENY



@pytest.mark.parametrize(
    "command,expected",
    [
        ("python -m pytest -q", Decision.ALLOW),
        ("git status --short", Decision.ALLOW),
        ("rm -rf /", Decision.DENY),
        ("git push origin main --force", Decision.DENY),
        ("GIT PUSH origin main --FORCE", Decision.DENY),
        ("mkfs.ext4 /dev/sda", Decision.DENY),
        ("rm notes.txt", Decision.ASK),
        ("del notes.txt", Decision.ASK),
        ("erase notes.txt", Decision.ASK),
        ("rmdir /s /q cache", Decision.ASK),
        ("rd /s /q cache", Decision.ASK),
        ("Remove-Item notes.txt", Decision.ASK),
        ("DEL notes.txt", Decision.ASK),
        ("git status --short && del notes.txt", Decision.ASK),
        (
            "del notes.txt && git push origin main --force",
            Decision.DENY,
        ),
        ("npm i playwright", Decision.ASK),
        ("npm install playwright", Decision.ASK),
        ("cd ui && NPM  I -D playwright", Decision.ASK),
        ("npm init", Decision.ALLOW),
        ("npm i && rm -rf /", Decision.DENY),
        ("uv add rich", Decision.ASK),
        ("", Decision.DENY),
        ("   ", Decision.DENY),
    ],
)
def test_check_command_classifies_risk(
    tmp_path, command, expected
):
    policy = SafetyPolicy(workspace_root=str(tmp_path))
    assert policy.check_command(command) is expected