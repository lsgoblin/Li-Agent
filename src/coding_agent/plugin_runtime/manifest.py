"""Read installed declarations without importing any implementation or searching sys.path."""

from dataclasses import dataclass
import re
import tomllib

from .installation import INSTALL
from .types import PluginDescriptor, PluginSource, _names

ROOT = INSTALL / "plugins"
_REQUIRED = {"id", "version", "api_version", "entry", "capabilities", "tools", "commands",
             "requires", "optional", "provides"}
_ALLOWED = {"tools", "commands", "storage", "prompts", "network", "subprocess", "resources", "services"}
_NAME = r"[a-z][a-z0-9_]{0,63}"
_SERVICE = r"(?=[^@]{1,128}@)[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)*@[1-9][0-9]{0,3}"


def installed_bytes(path, limit=65536):
    try:
        if not path.is_relative_to(INSTALL) or path.resolve(strict=True) != path or not path.is_file():
            raise ValueError("安装资源越界或发生重定向")
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
    except (OSError, RuntimeError) as exc:
        raise ValueError("安装资源不可用") from exc
    if len(data) > limit:
        raise ValueError("安装资源过大")
    return data


def directory(key):
    if not isinstance(key, str) or not re.fullmatch(r"builtin\.[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){0,2}", key):
        raise ValueError("官方插件 ID 或目录无效")
    return ROOT.joinpath(*key.split(".")[1:])


@dataclass(frozen=True)
class TerminalCommand:
    """Help and placement only. Never authorizes a callback or grants a capability."""

    name: str
    before: str
    help: str
    visibility: str = "selected"
    detail_plugin: str = ""
    detail: str = ""
    inactive_detail: str = ""


def _terminal(key, data):
    detail = {"detail_plugin", "detail", "inactive_detail"}
    base = {"name", "before", "help"}
    if (not isinstance(data, dict) or (data.keys() - {"visibility"}) not in (base, base | detail)
            or any(not isinstance(s, str) or not s.strip() or not s.isprintable() for s in data.values())
            or any(not re.fullmatch("/" + _NAME, data[k]) for k in ("name", "before"))
            or data.get("visibility", "selected") not in ("configured", "selected")
            or data["help"].count("{detail}") != int("detail_plugin" in data)):
        raise ValueError(f"{key} 终端命令声明无效")
    if "detail_plugin" in data:
        directory(data["detail_plugin"])
    return TerminalCommand(**data)


@dataclass(frozen=True)
class Manifest:
    descriptor: PluginDescriptor
    tools: tuple[str, ...]
    commands: tuple[str, ...]
    help: tuple[tuple[str, str], ...]
    requires: tuple[str, ...]
    optional: tuple[str, ...]
    provides: tuple[str, ...]
    explicit: bool
    restricted: tuple[str, ...]
    session_key: str | None
    terminal: TerminalCommand | None = None


def read_manifest(key, *, service=False):
    path = directory(key) / "plugin.toml"
    try:
        raw = installed_bytes(path)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"{key} 清单不可用") from exc
    return parse_manifest(key, raw, service=service)


def parse_manifest(key, raw, *, service=False):
    """Validate the very bytes retained by the trusted installation snapshot."""
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"{key} 清单不可用") from exc
    if _REQUIRED - data.keys() or data.keys() - _REQUIRED - {"explicit", "restricted", "help", "session_key", "terminal"}:
        raise ValueError(f"{key} 清单缺少字段或含未知字段")
    if data["id"] != key or data["entry"] != "plugin.py:register":
        raise ValueError(f"{key} 清单身份或入口不匹配")
    desc = PluginDescriptor(id=key, source=PluginSource.BUILTIN, author="Li-Agent", version=data["version"],
                            api_version=data["api_version"], capabilities=data["capabilities"])
    caps = set(desc.capabilities)
    if caps - _ALLOWED or service != ("services" in caps):
        raise ValueError(f"{key} 能力或服务来源无效")
    tools = _names(data["tools"], "tools", _NAME)
    commands = _names(data["commands"], "commands", "/" + _NAME)
    if tools and "tools" not in caps or commands and "commands" not in caps or any(
            name.startswith("mcp__") for name in tools):
        raise ValueError(f"{key} 名称或能力声明无效")
    descriptions = data.get("help", {})
    if (not isinstance(descriptions, dict) or descriptions.keys() != set(commands)
            or any(not isinstance(v, str) or not v.strip() or not v.isprintable() for v in descriptions.values())):
        raise ValueError(f"{key} 命令帮助无效")
    requires, optional, provides = (_names(data[k], k, _SERVICE) for k in ("requires", "optional", "provides"))
    if bool(provides) != service or len({s.split("@")[0] for s in requires + optional}) != len(requires + optional):
        raise ValueError(f"{key} 服务声明无效")
    explicit = data.get("explicit", False)
    restricted = _names(data.get("restricted", []), "restricted", "child|workspace")
    storage = data.get("session_key")
    if type(explicit) is not bool or storage is not None and (
            "storage" not in caps or not isinstance(storage, str) or not re.fullmatch(_NAME, storage)):
        raise ValueError(f"{key} 启用或存储约束无效")
    terminal = _terminal(key, data["terminal"]) if "terminal" in data else None
    if terminal and (service or terminal.name in commands):
        raise ValueError(f"{key} 终端命令归属冲突")
    return Manifest(desc, tools, commands, tuple(descriptions.items()), requires, optional, provides,
                    explicit, restricted, storage, terminal)
