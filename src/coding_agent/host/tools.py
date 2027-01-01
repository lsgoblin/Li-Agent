"""Python 工具注入入口，Shell 工厂仅在已安装时按需解析。"""

from coding_agent.host.shell.bash_options import BashOptions
from coding_agent.host.shell.local_bash import create_local_bash_operations

__all__ = ["build_default_registry"]


def __getattr__(name):
    # 共享执行层加载时无需初始化插件或宿主。
    if name == "create_bash_tool":
        from coding_agent.plugin_runtime.inventory import PACKAGES
        if "builtin.shell" not in PACKAGES:
            raise AttributeError(name)
        return PACKAGES["builtin.shell"].module().create_bash_tool
    if name == "build_default_registry":
        from coding_agent.host.tool_registry import build_default_registry
        return build_default_registry
    raise AttributeError(name)
