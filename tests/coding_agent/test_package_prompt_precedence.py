"""可信项目包模板的跨作用域优先级、未授信回落与实际 CLI 展开。"""

import json
import os
import subprocess
import sys
import threading
import zipfile
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from coding_agent.host.config import Config
from coding_agent.host.packages import install, remove
from coding_agent.core.prompt_templates import discover_prompt_templates, expand_prompt_input
from coding_agent.host.session.store import SessionStore


def template(anchor, name, body):
    path = anchor / ".coding-agent/prompts" / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path.resolve()


def make_wheel(directory, name, *, prompts=None, version="1.0.0"):
    directory.mkdir(parents=True, exist_ok=True)
    dist = name.replace("-", "_")
    wheel = directory / f"{dist}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr(f"{dist}-{version}.dist-info/METADATA",
                         f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
        for prompt, body in (prompts or {}).items():
            archive.writestr(f"prompts/{prompt}.md", body)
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


def test_trusted_project_package_beats_user_local_and_user_package(environment, tmp_path):
    home, workspace, config = environment
    user_local = template(home, "dup", "user-local")
    user_package = make_wheel(tmp_path / "user", "user-pkg", prompts={"dup": "user-package"})
    project_package = make_wheel(tmp_path / "project", "project-pkg", prompts={"dup": "project-package"})
    install(user_package, scope="user")
    install(project_package, scope="project", workspace=workspace)

    trusted = replace(config, trust_project_resources=True)
    found, diagnostics = discover_prompt_templates(trusted)
    assert found["dup"].read_text(encoding="utf-8") == "project-package"
    assert any(str(user_local) in item and "用户本地" in item for item in diagnostics)
    assert any("用户包" in item for item in diagnostics)
    assert expand_prompt_input("/prompt:dup", trusted) == "project-package"

    project_local = template(workspace, "dup", "project-local")
    found, diagnostics = discover_prompt_templates(trusted)
    assert found["dup"] == project_local
    assert any("项目包" in item for item in diagnostics)
    assert expand_prompt_input("/prompt:dup", trusted) == "project-local"

    found, _ = discover_prompt_templates(config)
    assert found["dup"] == user_local
    assert expand_prompt_input("/prompt:dup", config) == "user-local"

    user_local.unlink()
    found, _ = discover_prompt_templates(config)
    assert found["dup"].read_text(encoding="utf-8") == "user-package"


def test_untrusted_project_package_is_hidden_and_user_package_remains(environment, tmp_path):
    home, workspace, config = environment
    user = make_wheel(tmp_path / "user", "user-pkg", prompts={"user-only": "user"})
    project = make_wheel(tmp_path / "project", "project-pkg", prompts={"project-only": "project"})
    install(user, scope="user")
    install(project, scope="project", workspace=workspace)

    found, _ = discover_prompt_templates(config)
    assert found == {"user-only": home / ".coding-agent/packages/user-pkg/1.0.0/prompts/user-only.md"}
    assert "project-only" not in found
    assert expand_prompt_input("/prompt:user-only", config) == "user"
    with pytest.raises(ValueError, match="未知提示模板"):
        expand_prompt_input("/prompt:project-only", config)

    trusted = replace(config, trust_project_resources=True)
    found, _ = discover_prompt_templates(trusted)
    assert found["user-only"].read_text(encoding="utf-8") == "user"
    assert found["project-only"].read_text(encoding="utf-8") == "project"


def test_package_prompt_install_and_remove_visible_on_rediscovery(environment, tmp_path):
    home, _, config = environment
    local = template(home, "local", "local")
    wheel = make_wheel(tmp_path / "wheels", "prompt-pkg", prompts={"temp": "package"})
    install(wheel, scope="user")
    found, _ = discover_prompt_templates(config)
    assert found["temp"].read_text(encoding="utf-8") == "package"
    assert found["local"] == local

    remove("prompt-pkg", scope="user")
    found, _ = discover_prompt_templates(config)
    assert "temp" not in found and found["local"] == local


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.server.requests.append(self.rfile.read(length) if length else b"")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        chunk = {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "test-model",
                 "choices": [{"index": 0, "delta": {"content": "seen"}, "finish_reason": None}]}
        self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
        done = {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "test-model",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
        self.wfile.write(("data: " + json.dumps(done) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        self.close_connection = True


def test_real_cli_process_expands_package_template_once(environment, tmp_path):
    home, workspace, _ = environment
    wheel = make_wheel(tmp_path / "wheels", "prompt-pkg", prompts={"review": "package $1"})
    install(wheel, scope="user")

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    server.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    environ = dict(os.environ)
    environ.update({
        "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
        "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
        "AGENT_API_KEY": "synthetic-key",
        "AGENT_BASE_URL": f"http://127.0.0.1:{server.server_address[1]}/v1",
        "AGENT_MODEL": "test-model",
        "AGENT_SESSION_DIR": str(tmp_path / "sessions"),
        "HOME": str(home), "USERPROFILE": str(home),
    })
    try:
        proc = subprocess.run(
            [sys.executable, "-c", "from coding_agent.cli.main import main; main()",
             "run", "--json", "/prompt:review value"],
            cwd=str(workspace), env=environ, capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
    finally:
        server.shutdown()
    assert proc.returncode == 0, proc.stderr
    events = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    state = SessionStore(tmp_path / "sessions").load(events[0]["session_id"])
    assert [message["content"] for message in state.messages if message["role"] == "user"] == ["package value"]
    body = server.requests[-1].decode("utf-8")
    assert "package value" in body and "/prompt:review" not in body
