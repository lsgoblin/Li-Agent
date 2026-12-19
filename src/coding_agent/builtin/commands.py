"""聊天内置插件命令返回配置、反馈与可选的输入草稿。"""

from ..plugin_runtime import PluginContext, register_plugins
from ..plugin_runtime.discovery import selected
from ..plugin_runtime.registry import Registration
from . import plan, review, todo, usage_monitor
from .registry import BUILTINS, PLUGIN_COMMANDS

ENTRIES = {"builtin.plan": plan.register_command, "builtin.review": review.register_command,
           "builtin.todo": todo.register_command, "builtin.usage_monitor": usage_monitor.register}


def dispatch(command, args, config, store, session_id):
    name = command.removeprefix("/")
    plugin_id, _ = PLUGIN_COMMANDS["/" + name]
    if plugin_id not in ENTRIES or not selected(config, plugin_id):
        raise ValueError(f"{plugin_id} 未启用")
    descriptor = next(d for d in BUILTINS if d.id == plugin_id)
    commands = {}

    def add(key, description, handler):
        commands[key] = handler

    register_plugins([(descriptor, ENTRIES[plugin_id])],
                     context_factory=lambda d: PluginContext(d, commands=Registration(add)))
    return commands[name](args, config, store, session_id)
