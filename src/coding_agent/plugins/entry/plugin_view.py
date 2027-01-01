"""聊天管理命令。清单只读静态描述，工具及提示段以宿主轮次快照为准。"""

from dataclasses import dataclass, replace
from pathlib import Path
import sys

from prompt_toolkit import PromptSession

from coding_agent.host.policy import selected
from coding_agent.plugin_runtime.inventory import OPERATIONS, PACKAGES
from coding_agent.host.catalog import DIAGNOSTICS, BUILTINS, PROJECT_COMMANDS, PROJECT_PLUGINS, TOOL_GROUPS
from coding_agent.host.config import project_resource_trust, read_settings
from coding_agent.host.view import preview_tokens
from coding_agent.host.disk import run_disk
from coding_agent.host.extensions import (
    EXTENSION_RELATIVE, ExtensionRuntime, _package_sources, format_extension_diagnostic,
)
from coding_agent.host.builder import AgentBuilder
from coding_agent.host.presets import BUILTIN_PRESETS, apply_preset, load_preset
from coding_agent.plugin_runtime.discovery import configured, discover, package_id
from coding_agent.host.permissions import authorized


@dataclass(frozen=True)
class Entry:
    origin: str
    version: str = ""
    provides: tuple = ()
    allowed: bool = True
    runtime: ExtensionRuntime | None = None


def inventory(config, group):
    root = config._bound_root
    # 仅为列举已关闭的入口而放开选择过滤，不调整信任或授权，不导入入口。
    scan = replace(config, plan_mode=False, enabled_plugins=None, disabled_plugins=(), preset_plugins=None)
    rows = {d.id: Entry("builtin", d.version, d.capabilities) for d in (*BUILTINS, *PROJECT_PLUGINS)}
    packages, _ = _package_sources(root, scan)
    for key in packages:
        rows[package_id(key[1])] = Entry(f"package {key[0]}", runtime=group.packages.get(key))
    legacy = root / EXTENSION_RELATIVE
    if legacy.is_file() or group.local.active:
        rows["project.legacy"] = Entry(f"project {legacy}", runtime=group.local)
    candidates, _ = discover(root, scan, packages)
    for key in candidates.keys() | group.plugins.keys():
        runtime = group.plugins.get(key)
        desc = runtime.descriptor if runtime else candidates[key].descriptor
        path = runtime.path if runtime else candidates[key].entry
        rows[key] = Entry(f"{desc.source.value} {path}", desc.version, desc.capabilities,
                          authorized(desc, config, root), runtime)
    return rows


def describe(config, group, key=None):
    rows = inventory(config, group)
    if key is not None and key not in rows:
        raise ValueError(f"未知插件：{key}")
    lines = [] if key else list(DIAGNOSTICS.values())
    for name in [key] if key else sorted(rows):
        item = rows[name]
        runtime = item.runtime
        if not config.harness.includes(name):
            state = "已停用（未被组合引用）"
        elif not selected(config, name):
            state = "已停用"
        elif not item.allowed:
            state = "未授权"
        elif item.origin == "builtin":
            state = "已选用"
            if name == "builtin.search" and not config.discovery_tools:
                state += "（搜索工具开关关闭）"
            if OPERATIONS.get(name) == "catalog" and config.no_skills:
                state += "（自动发现关闭）"
        elif runtime and runtime.active:
            state = "已激活"
        else:
            state = "未加载"
        lines.append(f"{name} · {state} · {item.origin} {item.version}".rstrip())
        if key:
            if item.origin == "builtin":
                for mount in config.harness.mounts:
                    if mount.plugin_id == name:
                        lines.extend("引入：" + " → ".join(path) for path in mount.paths)
                declared = [tool for tool, owner in TOOL_GROUPS.items() if owner == name]
                if declared:
                    lines.append("声明工具：" + "、".join(declared) + "（实际开放项见 /tools）")
            if item.provides:
                lines.append("声明：" + "、".join(item.provides))
            if runtime and runtime.active:
                if runtime.load_ms is not None:
                    lines.append(f"加载 {runtime.load_ms:.2f} ms")
                if runtime.commands:
                    lines.append("命令：" + " ".join("/" + command for command in runtime.commands))
                if runtime.tools.names():
                    lines.append("注册工具：" + "、".join(runtime.tools.names()) + "（生效项见 /tools）")
    return "\n".join(lines)


def toggle(config, group, key, enable, blocked, session_id):
    rows = inventory(config, group)
    if key not in rows:
        raise ValueError(f"未知插件：{key}")
    if enable and not config.harness.includes(key):
        raise ValueError(f"{key} 未被启动组合引用")
    if enable and not rows[key].allowed:
        raise ValueError(f"{key} 未授权，启用命令不授予执行权限")
    # 未获项目授权时仍可能提供命令帮助。显式停用也要关闭这个入口。
    project_command = any(owner == key for owner, _ in PROJECT_COMMANDS.values())
    active = configured(config, key) if project_command and not enable else selected(config, key)
    if enable == active:
        return config
    if OPERATIONS.get(key) == "plan" and config.plan_mode:
        raise ValueError("请先 /plan off 退出计划模式")
    if key in config.required_plugins:
        raise ValueError("不能停用预设必需插件")
    if session_id is not None:
        raise ValueError("会话已绑定插件组合，请先 /new 再调整")
    if enable and key not in blocked:
        raise ValueError("宿主或预设已限制该插件")
    disabled = tuple(x for x in config.disabled_plugins if x != key) if enable else (*config.disabled_plugins, key)
    return apply_preset(replace(config, disabled_plugins=disabled, preset_digest=None))


def presets(config):
    names = set(BUILTIN_PRESETS)
    user = Path.home().resolve() / ".coding-agent"
    roots = [user]
    if project_resource_trust(config._bound_root, read_settings(user / "settings.json"), config.trust_project_resources):
        roots.append(config._bound_workspace / ".coding-agent")
    for root in roots:
        folder = root / "presets"
        if folder.resolve() == folder:
            names.update(path.stem for path in folder.glob("*.toml"))
    lines = []
    for name in sorted(names):
        try:
            origin = load_preset(config, name).origin
        except (ValueError, OSError) as exc:
            origin = f"不可用 · {exc}"
        lines.append(f"{'*' if name == config.preset else '-'} {name} · {origin}")
    return "\n".join(lines)


def _prompt_view(command, caps):
    preview = caps.preview
    lines = ["当前配置检查轮次 · 扩展变换前 · 非历史请求"]
    if command == "/prompt show raw":
        lines.append(preview.text)
    elif command == "/prompt show":
        lines.append("\n\n".join(f"[{s.name} · 已遮盖]" if s.private else s.text for s in preview.sections))
    elif command == "/prompt":
        lines.extend(f"{i}. {s.name} · {s.source}" for i, s in enumerate(preview.sections, 1))
    else:
        def tokens(value):
            estimate = preview_tokens(value, caps.config.model)
            return "未知" if estimate is None else str(estimate)

        lines.append("顺序 · 名称 · 来源 · 类型 · 字符 · 估算 Token（本地权重，分段之和可能不同）")
        for s in preview.sections:
            shared = " · 共享 " + ", ".join(s.contributors) if len(s.contributors) > 1 else ""
            lines.append(f"{s.order} · {s.name} · {s.source} · {s.kind} · {len(s.text)} · {tokens(s.text)}{shared}")
        body = preview.text
        lines.append(f"system {len(body)} 字符 · {tokens(body)} Token · 工具 Schema {tokens(caps.registry.schemas())} Token")
    return "\n".join(lines)


async def _confirm_raw(terminal):
    if not isinstance(terminal, PromptSession) or not sys.stdin.isatty() or not sys.stdout.isatty():
        return False
    try:
        answer = await PromptSession().prompt_async("本地显示规则、记忆和插件原文，可能含敏感信息。输入 SHOW 确认 > ")
        return answer == "SHOW"
    except (EOFError, KeyboardInterrupt):
        return False


async def inspect_turn(command, config, group, store, session_id, *, terminal=None):
    if command == "/prompt show raw" and not await _confirm_raw(terminal):
        return "已取消原文预览。仅限本地交互终端确认。"
    from coding_agent.host.safety import project_only
    messages = (await run_disk(store.load, session_id)).messages if session_id else []
    delegated = bool(session_id and await run_disk(store.delegated_from, session_id))
    agent = await AgentBuilder.build(config, group)
    if command in ("/mcp", "/mcp tools") and (
            "builtin.mcp" not in PACKAGES or not configured(agent.config, "builtin.mcp")):
        raise ValueError("builtin.mcp 未启用")
    if command.startswith("/mcp"):
        from coding_agent.plugin_runtime.interfaces import interface
        if delegated or project_only(messages):
            return "当前任务禁止启动 MCP 服务。"
        if command == "/mcp":
            return await run_disk(interface("builtin.mcp").status, agent.config)
    async with agent.turn(messages, delegation=not delegated, delegated=delegated, activate=False,
                          discover_mcp=command == "/mcp tools") as caps:
        if command == "/mcp tools":
            lines = [name for name, info in caps.tool_info.items() if info.source == "builtin.mcp"]
            lines.extend(d.message for d in caps.diagnostics if d.path == Path("builtin.mcp"))
            return "\n".join(lines) or "当前没有可用的 MCP 工具，请用 /mcp 核对授权和权限。"
        if command == "/tools":
            requested = {call.get("function", {}).get("name") for message in messages
                         for call in message.get("tool_calls") or ()}
            lines = [f"{name} · {info.source} · {info.summary} · " +
                     ("有调用请求" if name in requested else "本会话未调用")
                     for name, info in caps.tool_info.items()]
            if not lines:
                lines.append("当前无可用工具")
            if selected(caps.config, "builtin.mcp"):
                lines.append("MCP 工具按轮次发现，使用 /mcp tools 单独检查。")
            filtered = [name for name, owner in TOOL_GROUPS.items()
                        if selected(caps.config, owner) and name not in caps.tool_info]
            if filtered:
                lines.append(f"已选插件中有 {len(filtered)} 项工具本轮未开放，详见 /plugins info <ID>。")
            if "read_image" in filtered and not caps.config.image_input_supported:
                lines.append("如需看图，请用 /model 选择已声明图片能力的模型。")
            return "\n".join(lines)
        if command in ("/prompt", "/prompt stats", "/prompt show", "/prompt show raw"):
            return await run_disk(_prompt_view, command, caps)
        if command == "doctor":
            await run_disk(lambda: caps.preview)
            return [format_extension_diagnostic(d) for d in caps.diagnostics if d.kind != "info"]
        plugins = [d.id for d in (*BUILTINS, *PROJECT_PLUGINS) if selected(config, d.id)]
        plugins.extend(key for key, runtime in caps.extensions.plugins.items() if runtime.active)
        plugins.extend(package_id(key[1]) for key, runtime in caps.extensions.packages.items() if runtime.active)
        if caps.extensions.local.active:
            plugins.append("project.legacy")
        return "\n".join((
            f"预设 {config.preset} · 模型 {config.model} · {'只读' if config.effective_permissions == 'read-only' else '受宿主权限控制'}",
            "工具：" + ("、".join(caps.registry.names()) or "无"),
            "已选内置及活动扩展：" + ("、".join(plugins) or "无"),
            "扩展命令：" + ("、".join(caps.extensions.commands) or "无"),
            caps.config.permission_summary(project_only(messages)),
            f"技能 {len(caps.catalog.skills)} · 输入预算 {config.input_token_budget}",
        ))
