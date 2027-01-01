"""本地启动检查与配置。诊断只输出白名单字段，不展开配置异常。"""

import json
import os
import sys
from pathlib import Path
from typing import NoReturn
from urllib.parse import urlsplit

import typer

from coding_agent.host.config import Config, MissingConnectionError, StartupEnv, read_settings
from coding_agent.host.disk import exclusive_file_lock, staged_write
from coding_agent.host.session.export import redact
from coding_agent.host.console.render import terminal_text

config_app = typer.Typer(add_completion=False, help="查看生效配置或管理用户默认模型。")


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(2)


def _endpoint(value: str) -> bool:
    try:
        url = urlsplit(value)
        return bool(value.isprintable() and url.hostname and url.port != 0 and url.username is None
                    and url.scheme in ("http", "https") and not url.query and not url.fragment
                    and not any(c.isspace() or c in "\\'\"" for c in value))
    except ValueError:
        return False


def _load(workspace: str | None) -> Config:
    try:
        env = StartupEnv()
        config = Config.from_env(env=env, workspace=workspace)
        config.require_credentials(config.model)
        return config
    except MissingConnectionError as exc:
        _fail(f"缺少 {', '.join(exc.fields)}。请检查环境变量、.env 或用户设置。")
    except (ValueError, OSError, RuntimeError, OverflowError):
        _fail("配置无效或不完整。检查启动目录 .env、环境变量、用户及受信项目设置，"
              "确认 AGENT_MODEL、AGENT_BASE_URL 和 AGENT_API_KEY 或服务商配置。")


def doctor(workspace: str | None = typer.Option(None, "--workspace", "-w")) -> None:
    """离线检查模型配置、工作区和会话目录，不发请求。"""
    typer.echo(f"Python {sys.version.split()[0]}")
    config = _load(workspace)
    if not _endpoint(config.base_url):
        _fail("模型端点格式异常，请检查 HTTP(S) 地址、认证信息及查询参数。")
    typer.echo("模型与凭据已配置，未验证远端可用性。")
    try:
        root = Path(config.workspace)
        if not root.is_dir() or not os.access(root, os.R_OK | os.X_OK):
            _fail("工作区不存在或不可访问。")
        directory = Path(config.session_dir).absolute()
        while not directory.exists() and not directory.is_symlink():
            if directory == directory.parent:
                _fail("找不到会话目录的上级目录。")
            directory = directory.parent
        if not directory.is_dir() or not os.access(directory, os.W_OK | os.X_OK):
            _fail("会话目录或其上级目录不可写。")
    except (OSError, ValueError):
        _fail("无法检查工作区或会话目录。")
    typer.echo("工作区可访问，会话目录权限检查通过（未试写）。")


def _interactive() -> None:
    if not (sys.stdin and sys.stdin.isatty() and sys.stdout and sys.stdout.isatty()):
        _fail("配置写入需要交互式终端。")


def _valid_model(value: str) -> bool:
    return bool(value) and value.isprintable() and not any(c.isspace() for c in value)


def init() -> None:
    """在启动目录新建 .env，仅保存端点与模型。"""
    path = Path(".env")
    if path.exists() or path.is_symlink():
        _fail(".env 已存在，未覆盖。请手动编辑。")
    _interactive()
    typer.echo("仅在可信目录初始化。请确认端点可信，已有进程凭据可能发送至该端点。")
    url = typer.prompt("模型 API 地址（不含密钥）").strip()
    if not _endpoint(url):
        _fail("需要不含用户信息、查询参数或片段的 HTTP(S) 地址。")
    model = typer.prompt("模型 ID").strip()
    if not _valid_model(model) or "'" in model or '"' in model:
        _fail("模型 ID 不能为空或含空白、引号。")
    typer.confirm("在当前目录新建 .env？", abort=True)
    try:
        content = f"AGENT_BASE_URL={url}\nAGENT_MODEL={model}\n"
        with staged_write(path, content.encode()) as temporary:
            os.link(temporary, path)
    except OSError:
        _fail("无法新建 .env，请检查文件是否存在及目录权限。")
    typer.echo("已创建 .env。请在进程环境中设置 AGENT_API_KEY，再运行 li-agent doctor。")


@config_app.command("show")
def show(workspace: str | None = typer.Option(None, "--workspace", "-w")) -> None:
    """查看新任务生效的模型、工作区与预算，隐藏端点与密钥。"""
    config = _load(workspace)
    try:
        secrets = (*Config.export_secrets_from_env(), config.api_key)
        values = {"model": config.model, "workspace": config.workspace,
                  "api_key": "[REDACTED]", "context_token_budget": config.context_token_budget,
                  "max_output_tokens": config.max_output_tokens, "model_max_retries": config.model_max_retries}
        for name, value in values.items():
            typer.echo(terminal_text(redact(f"{name}={value}", secrets)).replace("\n", "\\n"))
    except (OSError, ValueError, RecursionError):
        _fail("无法安全显示配置。")


@config_app.command("model")
def model(value: str | None = typer.Argument(None, help="用户默认模型 ID，与 --unset 二选一"),
          unset: bool = typer.Option(False, "--unset", help="清除用户默认模型")) -> None:
    """确认后设置或清除用户默认模型，环境和 .env 仍优先。"""
    if (value is None) != unset or (value is not None and not _valid_model(value)):
        _fail("请给出一个非空模型 ID 或 --unset。")
    _interactive()
    typer.confirm("更新 ~/.coding-agent/settings.json 中的默认模型？", abort=True)
    path = Path.home() / ".coding-agent/settings.json"
    lock = path.with_suffix(".lock")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink() or lock.is_symlink():
            _fail("拒绝写入符号链接。")
        with exclusive_file_lock(lock, "设置忙"):
            settings = read_settings(path)
            if unset:
                if "model" not in settings:
                    typer.echo("未设置用户默认模型。")
                    return
                del settings["model"]
            else:
                settings["model"] = value
            data = (json.dumps(settings, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
            if len(data) > 65536:
                _fail("用户设置将超过 64 KiB，未保存。")
            with staged_write(path, data) as temporary:
                os.replace(temporary, path)
    except (OSError, RuntimeError, ValueError):
        _fail("无法更新用户设置，请检查格式、锁和写权限。")
    typer.echo("已更新用户默认模型设置。AGENT_MODEL 环境变量和 .env 优先。")
