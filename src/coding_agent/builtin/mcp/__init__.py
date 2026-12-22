"""本地 MCP 插件。状态查询、工具预览和未启用的轮次均不导入可选 SDK。"""

from dataclasses import dataclass, field
from pathlib import Path
import re

from ...config import read_settings

ID = "builtin.mcp"
PREFIX = "mcp__"
INSTALL = "缺少 MCP 依赖，请运行 uv sync --extra mcp。"


def settings(config):
    config.check_workspace_binding()
    if ID in config.plugin_config:
        value = config.plugin_config[ID]
    else:
        path = Path.home().resolve() / ".coding-agent/settings.json"
        if path.resolve() != path:
            raise ValueError("MCP 用户设置路径已重定向。")
        projects = read_settings(path).get("mcpProjects", {})
        value = projects.get(str(config._bound_root)) if isinstance(projects, dict) else None
    return value if isinstance(value, dict) else {}


def enabled(config):
    try:
        return settings(config).get("enabled") is True
    except (ValueError, OSError, RuntimeError):
        return False


@dataclass(frozen=True)
class Server:
    name: str
    command: str = field(repr=False)
    args: tuple[str, ...] = field(repr=False)
    tools: tuple[str, ...]
    timeout: int
    max_calls: int
    max_bytes: int

    identity: tuple = field(repr=False)

    def alias(self, tool):
        return f"{PREFIX}{self.name}__{tool}"

    def allowed(self, config):
        return tuple(t for t in self.tools if config.allowed_tools is None or self.alias(t) in config.allowed_tools)


def _identity(command, args):
    # Include the resolved interpreter and explicit script files in the grant.
    paths = [Path(command), *(Path(a) for a in args if Path(a).is_absolute()
                             and Path(a).suffix.lower() in {".py", ".js", ".cjs", ".mjs", ".sh"})]
    result = []
    try:
        for path in paths:
            target = path.resolve(strict=True)
            info = target.stat()
            if not target.is_file():
                raise ValueError("服务程序必须是普通文件")
            result.append((str(target), info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns))
    except (OSError, RuntimeError):
        raise ValueError("无法核验服务程序或脚本") from None
    return tuple(result)


def _parse(name, options):
    if options.keys() - {"enabled", "type", "command", "args", "allowed_tools", "timeout", "max_calls", "max_bytes"}:
        raise ValueError("有未知配置项")
    if options.get("type", "stdio") != "stdio":
        raise ValueError("仅支持 stdio")
    command, args = options.get("command"), options.get("args", [])
    if not isinstance(command, str) or "\0" in command or not Path(command).is_absolute():
        raise ValueError("command 需要可执行文件的绝对路径")
    if not isinstance(args, list) or not all(isinstance(a, str) and "\0" not in a for a in args):
        raise ValueError("args 必须是字符串列表")
    tools = options.get("allowed_tools")
    if (not isinstance(tools, list) or not 1 <= len(tools) <= 32
            or not all(isinstance(t, str) and re.fullmatch(r"[a-zA-Z0-9_-]+", t)
                       and len(PREFIX + name + "__" + t) <= 64 for t in tools)
            or len(set(tools)) != len(tools)):
        raise ValueError("请用 allowed_tools 明确授权 1～32 个不重复的工具，映射后名称最多 64 字符")

    def limit(key, default, maximum):
        value = options.get(key, default)
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError(f"{key} 应为 1～{maximum} 的整数")
        return value

    return Server(name, command, tuple(args), tuple(tools), limit("timeout", 15, 120),
                  limit("max_calls", 20, 100), limit("max_bytes", 8192, 65536), _identity(command, args))


def servers(config):
    """仅接受宿主显式设置。项目配置、预设和服务自报的注解均不能授予执行权限。"""
    from ...plugin_runtime.discovery import selected

    if config.execution_stopped() or not selected(config, ID):
        return {}, ["MCP 未启用。请检查用户设置 mcpProjects 和预设。"]
    if config.effective_permissions not in ("default", "full-access"):
        return {}, ["当前权限禁止启动 MCP 服务。"]
    options = settings(config)
    values = options.get("servers")
    if options.get("enabled") is not True or not isinstance(values, dict) or len(values) > 8:
        return {}, ["请配置 servers 对象，最多 8 个本地服务。"]
    active, issues = {}, []
    for name, entry in values.items():
        if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*", name) or len(name) > 24:
            issues.append("MCP 服务名无效。")
            continue
        if not isinstance(entry, dict) or type(entry.get("enabled", False)) is not bool:
            issues.append(f"{name} 配置无效。")
            continue
        if not entry.get("enabled"):
            continue
        try:
            server = _parse(name, entry)
        except ValueError as exc:
            issues.append(f"{name}：{exc}")
            continue
        if server.allowed(config):
            active[name] = server
    return active, issues


def authorized(config, server):
    try:
        return servers(config)[0].get(server.name) == server
    except (ValueError, OSError, RuntimeError):
        return False


def status(config):
    from importlib.util import find_spec

    active, issues = servers(config)
    lines = ["MCP · 本地配置（未启动服务）"]
    for server in active.values():
        lines.append(f"{server.name} · stdio · 授权工具 " + "、".join(server.allowed(config)))
    if not active and not issues:
        issues.append("当前没有已启用且有工具授权的服务。")
    if active and (not find_spec("mcp") or not find_spec("jsonschema")):
        issues.append(INSTALL)
    return "\n".join([*lines, *issues])
