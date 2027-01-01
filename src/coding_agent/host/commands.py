"""内置命令宿主。只向解析器传递参数和只读事实，校验来源后才执行请求。"""

from dataclasses import replace

from coding_agent.host.preset_binding import BUILTIN_PRESETS, bind_preset
from coding_agent.host.storage import session_operation
from coding_agent.host.contributions import contribute
from coding_agent.plugin_runtime.inventory import OPERATIONS
from coding_agent.host.catalog import CommandAction, PLUGIN_COMMANDS, PACKAGES


def _resolve(command, config):
    if command not in PLUGIN_COMMANDS:
        raise ValueError("未知内置插件命令")
    owner, _ = PLUGIN_COMMANDS[command]
    candidate = PACKAGES[owner]
    handlers = {}

    def add(source, name, description, handler, *, render=None):
        if (source != owner or "/" + name not in candidate.manifest.commands or name in handlers
                or not callable(handler)):
            raise ValueError("内置命令归属冲突")
        handlers[name] = handler, render

    contribute(config, "commands", {owner}, add,
               inputs=lambda _: {"help": dict(candidate.manifest.help)})
    if not handlers:
        raise ValueError(f"{owner} 未启用")
    return owner, handlers[command[1:]]


def dispatch(command, args, config, store, session_id):
    command = "/" + command.removeprefix("/")
    owner, (handler, render) = _resolve(command, config)
    candidate = PACKAGES[owner]
    key = candidate.manifest.session_key
    grant = OPERATIONS.get(owner)
    fact = session_id is not None if key else config.plan_mode if grant == "plan" else None
    action, notice, draft = handler(tuple(args), fact)
    if not isinstance(notice, str) or (draft is not None and not isinstance(draft, str)):
        raise ValueError("内置命令的反馈或草稿无效")
    if action is None and draft is None:
        return config, notice, None

    # 来源和操作都匹配才允许访问宿主。外部命令从不进入此分发器。
    if grant and grant.startswith("preset.") and action is CommandAction.USE_PRESET:
        preset = grant.split(".", 1)[1]
        if session_id is not None and config.preset != preset:
            raise ValueError("请先 /new 再使用 /review，已有会话保留原预设")
        if config.preset not in (None, "coding", preset) or config.plan_mode:
            raise ValueError("请从新的 Coding 会话启动审查")
        target = config if config.preset == preset else replace(config, preset=preset, preset_digest=None)
        return bind_preset(target, BUILTIN_PRESETS[preset]), notice, draft

    if grant == "plan" and (
            action is CommandAction.PLAN_ON or action is CommandAction.PLAN_OFF):
        enabled = action is CommandAction.PLAN_ON
        if not enabled and config.host_plan_mode:
            raise ValueError("宿主强制开启规划模式，不能通过 /plan off 解除")
        if enabled and config.required_plugins:
            raise ValueError("规划模式无法停用预设必需插件，请新建独立会话")
        updated = config.with_session_plan(enabled)
        if session_id is not None:
            store.set_plan_mode(session_id, enabled)
        return updated, notice, None

    if key and action is CommandAction.READ_SESSION and session_id is not None and callable(render):
        with store.claim(session_id):
            read = session_operation(config, owner, key, read_only=True)
            return config, render(read), None

    if grant == "metrics" and action is CommandAction.READ_METRICS and callable(render):
        return config, render(store.metrics(session_id) if session_id else []), None

    raise ValueError("内置命令无权请求此操作")
