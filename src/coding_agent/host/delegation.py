"""Persist upper bounds, never authority. Reopening a child intersects with the current host."""

from dataclasses import replace

from coding_agent.host.config import PERMISSIONS


LOCAL_TOOLS = frozenset({"read", "read_image", "find", "grep", "ls", "write", "edit", "bash"})
LIMITS = ("max_active_seconds", "max_parallel_calls", "max_tool_calls", "max_model_requests")


def capture(config, tools):
    return {"permissions": config.effective_permissions, "approval": config.approval_policy,
            "tools": sorted(LOCAL_TOOLS.intersection(tools)),
            "limits": {name: getattr(config, name) for name in LIMITS},
            "audit": config.security_audit}


def restore(config, header):
    parent = header.get("delegated_from")
    if not parent:
        return config
    policy = header.get("delegation_scope")
    if policy is None:
        return replace(config, _delegated_from=parent, permission_limit="read-only",
                       _delegated_tools=("read", "grep", "find", "ls"))
    if (not isinstance(policy, dict) or policy.get("permissions") not in PERMISSIONS
            or policy.get("approval") not in ("ask", "never") or type(policy.get("audit")) is not bool
            or not isinstance(policy.get("tools"), list)
            or not all(isinstance(name, str) and name in LOCAL_TOOLS for name in policy["tools"])
            or not isinstance(policy.get("limits"), dict) or set(policy["limits"]) != set(LIMITS)):
        raise ValueError("委派权限记录无效")
    limits = {}
    for name, limit in policy["limits"].items():
        if limit is not None:
            if type(limit) is not int or limit < 1:
                raise ValueError("委派预算记录无效")
            limits[name] = min(limit, getattr(config, name) or limit)
    ceiling = min(config.permission_limit, policy["permissions"], "default", key=PERMISSIONS.index)
    approval = "never" if "never" in (config.approval_policy, policy["approval"]) else "ask"
    tools = tuple(name for name in policy["tools"]
                  if config._delegated_tools is None or name in config._delegated_tools)
    return replace(config, permission_limit=ceiling, approval_policy=approval, _delegated_from=parent,
                   _delegated_tools=tools, security_audit=config.security_audit or policy["audit"],
                   **limits)
