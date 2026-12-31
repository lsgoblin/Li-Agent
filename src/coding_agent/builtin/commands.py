"""内置命令宿主。只向解析器传递参数和只读事实，校验来源后才执行请求。"""

from dataclasses import replace
from functools import partial

from ..core.preset import BUILTIN_PRESETS, bind_preset
from ..tools.todo import progress
from . import plan, review, todo, usage_monitor
from .contributions import contribute, task_storage
from .registry import CommandAction, PLUGIN_COMMANDS


def _entry(command, handler, ctx):
    _, description = PLUGIN_COMMANDS[command]
    ctx.commands.register(command[1:], description, handler)


ENTRIES = {
    PLUGIN_COMMANDS[key][0]: partial(_entry, key, handler)
    for key, handler in (
        ("/plan", plan.command), ("/review", review.command),
        ("/todo", todo.command), ("/usage", usage_monitor.command),
    )
}


def _resolve(command, config):
    if command not in PLUGIN_COMMANDS:
        raise ValueError("未知内置插件命令")
    owner, _ = PLUGIN_COMMANDS[command]
    if owner not in ENTRIES:
        raise ValueError(f"{owner} 未启用")
    handlers = {}

    def add(source, name, description, handler):
        if name != command[1:] or source != owner or name in handlers or not callable(handler):
            raise ValueError("内置命令归属冲突")
        handlers[name] = handler

    contribute(config, "commands", {owner: ENTRIES[owner]}, add)
    if not handlers:
        raise ValueError(f"{owner} 未启用")
    return owner, handlers[command[1:]]


def dispatch(command, args, config, store, session_id):
    command = "/" + command.removeprefix("/")
    owner, handler = _resolve(command, config)
    fact = {"/plan": config.plan_mode, "/todo": session_id is not None}.get(command)
    action, notice, draft = handler(tuple(args), fact)
    if not isinstance(notice, str) or (draft is not None and not isinstance(draft, str)):
        raise ValueError("内置命令的反馈或草稿无效")
    if action is None and draft is None:
        return config, notice, None

    # 来源和操作都匹配才允许访问宿主。外部命令从不进入此分发器。
    if (command, owner) == ("/review", "builtin.review") and action is CommandAction.REVIEW:
        if session_id is not None and config.preset != "review":
            raise ValueError("请先 /new 再使用 /review，已有会话保留原预设")
        if config.preset not in (None, "coding", "review") or config.plan_mode:
            raise ValueError("请从新的 Coding 会话启动审查")
        target = config if config.preset == "review" else replace(config, preset="review", preset_digest=None)
        return bind_preset(target, BUILTIN_PRESETS["review"]), notice, draft

    if (command, owner) == ("/plan", "builtin.plan") and (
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

    if (command, owner) == ("/todo", "builtin.todo") and action is CommandAction.TODO and session_id is not None:
        with store.claim(session_id):
            return config, progress(task_storage(config, read_only=True)), None

    if (command, owner) == ("/usage", "builtin.usage_monitor") and action is CommandAction.USAGE:
        return config, usage_monitor.report(store.metrics(session_id) if session_id else []), None

    raise ValueError("内置命令无权请求此操作")
