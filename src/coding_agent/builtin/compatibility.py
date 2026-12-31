"""Historical identities and ordering only. No import path, grant or executable code."""

from types import MappingProxyType

PLUGIN_ORDER = tuple("builtin." + key for key in (
    "coding", "filesystem", "shell", "search", "todo", "plan", "review", "memory",
    "subagent", "skills", "templates", "usage_monitor", "web_fetch", "web_search", "browser", "mcp",
))
TOOLS = MappingProxyType({
    "read": "builtin.filesystem", "read_image": "builtin.filesystem", "edit": "builtin.filesystem",
    "bash": "builtin.shell", "write": "builtin.filesystem", "grep": "builtin.search", "find": "builtin.search",
    "todo": "builtin.todo", "memory": "builtin.memory", "web_fetch": "builtin.web_fetch",
    "web_search": "builtin.web_search", "browser": "builtin.browser", "ls": "builtin.search",
    "delegate_task": "builtin.subagent",
})
COMMANDS = MappingProxyType({
    "/usage": "builtin.usage_monitor", "/plan": "builtin.plan", "/todo": "builtin.todo",
    "/review": "builtin.review", "/memory": "builtin.memory", "/knowledge": "builtin.knowledge",
})
