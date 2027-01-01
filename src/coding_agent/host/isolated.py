"""Linux plugin boundary. Only host-pinned code and JSON arguments enter a worker."""

import asyncio
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
import re

from agent_core import tools as api
from coding_agent.host.catalog import RESERVED_TOOLS
from coding_agent.host.config import read_settings
from coding_agent.host.disk import run_disk
from coding_agent.host.shell.local_bash import linux_backend
from coding_agent.plugin_runtime.discovery import discover


MAX_OUTPUT = 65536
TIMEOUT = 5


def _settings(config):
    path = Path.home().resolve() / ".coding-agent/settings.json"
    if path.resolve() != path:
        raise ValueError("隔离配置路径无效")
    table = read_settings(path).get("isolatedPlugins", {})
    if not isinstance(table, dict):
        raise ValueError("isolatedPlugins 应按绝对项目根路径配置")
    grants = table.get(str(config._bound_root), {})
    if not isinstance(grants, dict):
        raise ValueError("隔离插件授权无效")
    return grants


def _candidate(config, item, grants):
    desc = item.descriptor
    key = f"{desc.source.value}:{desc.id}"
    pin = grants.get(key)
    if (not isinstance(pin, dict) or set(pin) != {"sha256", "tools"}
            or pin.get("sha256") != sha256(item.source).hexdigest()
            or desc.capabilities != ("tools",) or desc.config_keys
            or not isinstance(pin["tools"], dict) or not pin["tools"]):
        raise ValueError("隔离插件未固定、内容改变或声明超出工具权限")
    return pin


def _prepare(config, item, pin):
    config.check_workspace_binding()
    backend = linux_backend()
    if not backend or backend.is_relative_to(config._bound_root):
        raise ValueError("缺少可用的 Linux Bubblewrap")
    candidates, _ = discover(config._bound_root, config)
    if (config.execution_stopped() or config.trust_project_extensions is False
            or candidates.get(item.descriptor.id) != item or _candidate(config, item, _settings(config)) != pin):
        raise ValueError("隔离插件已撤权或入口已变化")
    # Only system Python and libraries. No project, home, /proc, /dev, sockets or host environment.
    argv = [str(backend), "--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent",
            "--new-session", "--cap-drop", "ALL", "--ro-bind", "/usr/lib", "/usr/lib",
            "--symlink", "usr/lib", "/lib", "--ro-bind", "/usr/bin/python3", "/usr/bin/python3"]
    if Path("/usr/lib64").is_dir():
        argv.extend(("--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/lib64", "/lib64"))
    bootstrap = Path(__file__).with_name("isolated_worker.py").read_text(encoding="utf-8")
    return [*argv, "--remount-ro", "/", "--", "/usr/bin/python3", "-I", "-S", "-B", "-c", bootstrap]


async def _exchange(argv, payload):
    pipe = asyncio.subprocess.PIPE
    start = asyncio.create_task(asyncio.create_subprocess_exec(
        *argv, stdin=pipe, stdout=pipe, stderr=asyncio.subprocess.DEVNULL, cwd="/",
        env={"LANG": "C.UTF-8"}, limit=MAX_OUTPUT, start_new_session=True,
    ))
    process = None
    try:
        process = await asyncio.shield(start)
        async with asyncio.timeout(TIMEOUT):
            process.stdin.write(payload)
            await process.stdin.drain()
            process.stdin.close()
            response = await process.stdout.readline()
            if (not response or len(response) > MAX_OUTPUT or await process.stdout.read(1)
                    or await process.wait() != 0):
                raise ValueError("invalid worker response")
            result = json.loads(response)
            if (type(result) is not list or len(result) != 2 or type(result[0]) is not bool
                    or type(result[1]) is not str or len(result[1].encode()) > MAX_OUTPUT):
                raise ValueError("invalid worker result")
            return api.ToolResult(*result)
    finally:
        async def reap():
            child = process or await start
            if child.returncode is None:
                try:
                    child.kill()
                except ProcessLookupError:
                    pass
            child.stdin.close()
            while await child.stdout.read(16384):
                pass
            await child.wait()

        cleanup = asyncio.create_task(reap())
        try:
            await asyncio.shield(cleanup)
        except asyncio.CancelledError:
            await cleanup
            raise


async def _call(config, item, pin, name, /, **arguments):
    try:
        argv = await run_disk(_prepare, config, item, pin)
        from coding_agent.host.session.export import known_keys, mask_known
        keys = (*known_keys(config), *await run_disk(config.export_secrets_from_env))
        packed = json.dumps(arguments, ensure_ascii=False, allow_nan=False)
        if mask_known(packed, keys) != packed or mask_known(arguments, keys) != arguments:
            raise ValueError("参数含有凭据")
        schema = pin["tools"][name]["parameters"]
        if set(arguments) - schema["properties"].keys() or set(schema.get("required", ())) - arguments.keys():
            raise ValueError("invalid arguments")
        public_api = await run_disk(Path(api.__file__).read_text, encoding="utf-8")
        payload = json.dumps(dict(name=name, source=item.source.decode("utf-8"), arguments=arguments,
                                  api=public_api), allow_nan=False, ensure_ascii=False).encode()
        if len(payload) > 512 * 1024:
            raise ValueError("request too large")
        result = await _exchange(argv, payload)
        await run_disk(_prepare, config, item, pin)
        return result
    except (ValueError, RuntimeError, OSError, TypeError, RecursionError):
        return api.ToolResult(False, "隔离插件不可用、授权已变化或调用超限。")


def isolated_tools(config):
    """Discovery parses only static files. No plugin code executes during registration."""
    from coding_agent.plugin_runtime.diagnostics import ExtensionDiagnostic
    root = config._bound_root
    if (not config.isolate_plugins or config.trust_project_extensions is False
            or config.effective_permissions not in ("default", "full-access") or config.execution_stopped()):
        return [], ()
    grants = _settings(config)
    candidates, _ = discover(root, config)
    tools, warnings, names = [], [], set(RESERVED_TOOLS)
    for item in candidates.values():
        try:
            pin = _candidate(config, item, grants)
            group = []
            for name, spec in pin["tools"].items():
                if (not re.fullmatch("[a-z][a-z0-9_]{0,63}", name) or name.startswith("mcp__")
                        or name in names or not isinstance(spec, dict)
                        or not isinstance(spec.get("description"), str)
                        or not isinstance(spec.get("parameters"), dict)):
                    raise ValueError("工具名冲突或声明无效")
                schema = spec["parameters"]
                if (schema.get("type") != "object" or not isinstance(schema.get("properties"), dict)
                        or not isinstance(schema.get("required", []), list)
                        or not all(isinstance(k, str) and k in schema["properties"] for k in schema.get("required", []))):
                    raise ValueError("隔离工具参数声明无效")
                group.append(api.Tool(name, spec["description"], schema, partial(_call, config, item, pin, name)))
            names.update(t.name for t in group)
            tools.extend(group)
        except ValueError as exc:
            warnings.append(ExtensionDiagnostic("warning", item.entry, str(exc)))
    return tools, tuple(warnings)
