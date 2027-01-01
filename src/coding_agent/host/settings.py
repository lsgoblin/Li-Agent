"""Read local settings and identify sensitive environment names without mounting any service."""

import json
import os
from pathlib import Path
import re

PERMISSIONS = ("read-only", "workspace-write", "default", "full-access")
APPROVAL_POLICIES = ("ask", "never")


def _dotenv_entries(path: str | Path):
    p = Path(path)
    if not p.is_file():
        return
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        yield key, value


def _env_name(name: str) -> str:
    return name.upper() if os.name == "nt" else name


def load_dotenv(path: str | Path = ".env") -> None:
    """把 .env 读进环境变量，已存在的变量不覆盖。"""
    StartupEnv(path).load()


class StartupEnv:
    """在同一启动流程内保留 .env 注入的来源，优先使用当前进程值。"""

    def __init__(self, path: str | Path = ".env") -> None:
        self.path = Path(path).absolute()
        self._entries = tuple((_env_name(key), value) for key, value in _dotenv_entries(self.path))
        self._applied: dict[str, str] = {}

    def load(self) -> None:
        for key, value in self._entries:
            if key not in os.environ:
                os.environ.setdefault(key, value)
                self._applied[key] = value
            elif os.environ[key] != self._applied.get(key):
                self._applied.pop(key, None)

    def api_key_status(self) -> tuple[str, str]:
        """按启动优先级检查本地配置，不向进程写入 .env。"""
        name = "AGENT_API_KEY"
        value = os.environ.get(name)
        source = "process_env"
        if value is None:
            value = next((value for key, value in self._entries if key == name), None)
            if value is None:
                return "none", "missing"
            source = "dotenv"
        elif self._applied.get(name) == value:
            source = "dotenv"
        return source, "configured" if value.strip() else "blank"

    def source(self, key: str) -> str:
        origin = self.path if key in self._applied else "进程环境"
        return f"{origin} [{key}]"


def project_root(workspace: Path) -> Path:
    return next((p for p in (workspace, *workspace.parents) if (p / ".git").exists()), workspace)


def read_settings(path: Path, *, parse_float=float) -> dict:
    try:
        with path.open("rb") as stream:
            data = stream.read(65537)
    except FileNotFoundError:
        return {}
    except OSError:
        raise ValueError(f"{path}：无法读取设置文件。") from None
    if len(data) > 65536:
        raise ValueError(f"{path}：设置文件超过 64 KiB。")
    try:
        value = json.loads(data.decode("utf-8-sig"), parse_float=parse_float)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}：JSON 格式错误（第 {exc.lineno} 行，第 {exc.colno} 列）。") from None
    except (ValueError, RecursionError):
        raise ValueError(f"{path}：设置必须是有效的 UTF-8 JSON。") from None
    if not isinstance(value, dict):
        raise ValueError(f"{path}：设置顶层必须是 JSON 对象。")
    return value


def credential_env_names(*, strict: bool = True) -> set[str]:
    """工具启动时严格检查。离线导出尽量保留所有可识别的脱敏项。"""
    names = {"AGENT_API_KEY", "AGENT_RPC_TOKEN", "LI_AGENT_TAVILY_SEARCH_KEY", "LI_AGENT_DEEPSEEK_SEARCH_KEY"}
    try:
        providers = read_settings(Path.home() / ".coding-agent/settings.json").get("providers", {})
    except ValueError:
        if strict:
            raise
        return names
    if not isinstance(providers, dict):
        if strict:
            raise ValueError("providers 必须是对象。")
        return names
    for item in providers.values():
        ref = item.get("apiKeyEnv") if isinstance(item, dict) else None
        if isinstance(ref, str) and re.fullmatch("[A-Za-z_][A-Za-z_0-9]*", ref):
            names.add(_env_name(ref))
        elif strict:
            raise ValueError("服务商的 apiKeyEnv 必须是环境变量名。")
    return names
