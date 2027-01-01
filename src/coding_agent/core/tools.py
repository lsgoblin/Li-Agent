"""Transitional import for callers migrating to coding_agent.host.tools."""

from coding_agent.host.tools import BashOptions, create_local_bash_operations, __getattr__

__all__ = ["build_default_registry"]
