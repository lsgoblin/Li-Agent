"""chat 内建命令的唯一名称与说明来源。

扩展命令注册时用同一集合做保留名冲突检查，避免 chat、run 等入口各持一份
带斜杠或不带斜杠的副本而漏判。名称统一不带前导 `/`。
"""

from coding_agent.host.compatibility import LOCAL_ONLY
from coding_agent.host.policy import AGENTS_ID, selected
from coding_agent.host.catalog import PLUGIN_COMMANDS, PROJECT_COMMANDS, RESERVED_COMMANDS
from ..plugin_runtime.discovery import configured

from coding_agent.host.terminal_commands import HOST_COMMANDS, _GROUP_HELP


LOCAL_COMMANDS = LOCAL_ONLY.union(PROJECT_COMMANDS)
COMMANDS = {}
for name, description in HOST_COMMANDS.items():
    if name == "/model":
        for group in (PROJECT_COMMANDS, PLUGIN_COMMANDS):
            COMMANDS.update({key: text for key, (_, text) in group.items()})
    COMMANDS[name] = description

# 扩展命令名不带 `/`，与 register_command 的校验规则一致。
COMMAND_NAMES = frozenset(name.removeprefix("/") for name in COMMANDS) | RESERVED_COMMANDS


def visible_commands(config):
    """隐藏未启用的插件命令，同时保留全部受保护名称。"""
    # /memory 默认仍可查看授权说明，实际读取与修改另外核对项目授权。
    visible = {key: text for key, text in COMMANDS.items()
               if (key not in PLUGIN_COMMANDS or selected(config, PLUGIN_COMMANDS[key][0]))
               and (key not in PROJECT_COMMANDS or configured(config, PROJECT_COMMANDS[key][0]))}
    from coding_agent.plugin_runtime.inventory import PACKAGES
    for command, owner in (("/skills", "builtin.skills"), ("/prompts", "builtin.templates")):
        if not selected(config, owner):
            visible.pop(command, None)
    if "builtin.mcp" not in PACKAGES or not configured(config, "builtin.mcp"):
        visible.pop("/mcp", None)
    if not selected(config, "builtin.subagent"):
        visible.pop("/subagents", None)
    elif AGENTS_ID not in PACKAGES:
        visible["/subagents"] = visible["/subagents"].replace(_GROUP_HELP + "、", "")
    elif not selected(config, AGENTS_ID):
        visible["/subagents"] = visible["/subagents"].replace(_GROUP_HELP, "group [show 组ID | stop 组ID [成员]]")
    return visible
