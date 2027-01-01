"""Compatibility imports for the installed RPC frontend."""

from coding_agent.host.entry import rpc_entry


def __getattr__(name):
    if name.startswith("__"):
        raise AttributeError(name)
    return getattr(rpc_entry().stdio, name)
