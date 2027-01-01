"""子角色独立于父预设，从本地可信配置加载。父模型只接收角色名。"""

from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
import re

from agent_ai.types import REASONING_EFFORTS

from coding_agent.host.catalog import TOOL_GROUPS
from coding_agent.host.permissions import READ_ONLY
from coding_agent.host.delegation import LOCAL_TOOLS
from coding_agent.host.presets import preset_roots, read_preset


@dataclass(frozen=True)
class Role:
    name: str
    prompt: str
    read_only: bool = False
    tools: tuple[str, ...] = tuple(sorted(LOCAL_TOOLS))
    model: str | None = None
    effort: str | None = None
    max_model_requests: int | None = None
    max_tool_calls: int | None = None
    origin: str = "builtin"

    def digest(self):
        return sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()


ROLES = {
    "explore": Role("explore", "Locate relevant code and trace dependencies. Cite paths and lines.", True),
    "plan": Role("plan", "Plan changes, dependencies, risks and verification. Do not implement.", True),
    "coding": Role("coding", "Implement the scoped change, verify it and report edits and remaining risks."),
    "review": Role("review", "Review for defects and regressions. Rank findings and cite file and line.", True),
    "test": Role("test", "Write and run targeted tests. Report failures, commands and uncovered cases."),
}


def role_names(config):
    names = set(ROLES)
    for root in preset_roots(config):
        directory = root / "presets"
        if directory.resolve() == directory:
            names.update(p.stem for p in directory.glob("*.toml")
                         if re.fullmatch("[a-z][a-z0-9_-]{0,63}", p.stem))
    return sorted(names.difference(config.disabled_subagent_roles))


def load_role(config, name):
    if not isinstance(name, str) or name in config.disabled_subagent_roles:
        raise ValueError("子 Agent 角色无效或已禁用。")
    roots = preset_roots(config)
    base = ROLES.get(name)
    # 内置角色只能由用户配置收紧。受信项目不能替换它们。
    path, data = read_preset(roots[-1:] if base else roots, name)
    if not path and not base:
        raise ValueError("子 Agent 角色不存在或项目未受信。")
    if data.keys() - {"role", "model", "reasoning_effort", "allowed_tools", "read_only",
                      "max_model_requests", "max_tool_calls", "enabled_plugins", "disabled_plugins"}:
        raise ValueError("子 Agent 角色含不支持的字段。")
    prompt = data.get("role", base.prompt if base else None)
    readonly = data.get("read_only", False)
    if not isinstance(prompt, str) or not prompt.strip() or type(readonly) is not bool:
        raise ValueError("角色需要非空 role 和布尔类型的 read_only。")
    readonly = readonly or bool(base and base.read_only)
    for key in ("max_model_requests", "max_tool_calls"):
        if key in data and (type(data[key]) is not int or data[key] < 1):
            raise ValueError(f"{key} 应为正整数。")
    for key in ("allowed_tools", "enabled_plugins", "disabled_plugins"):
        if key in data and (not isinstance(data[key], list)
                            or not all(isinstance(t, str) and t.strip() for t in data[key])):
            raise ValueError(f"{key} 应为名称列表。")
    tools = set(data.get("allowed_tools", READ_ONLY if readonly else LOCAL_TOOLS))
    if not tools <= (READ_ONLY if readonly else LOCAL_TOOLS):
        raise ValueError("角色请求了未授权的工具，或只读角色包含写入、执行工具。")
    tools.intersection_update(TOOL_GROUPS)
    if "enabled_plugins" in data:
        tools = {t for t in tools if TOOL_GROUPS[t] in data["enabled_plugins"]}
    tools = {t for t in tools if TOOL_GROUPS[t] not in data.get("disabled_plugins", ())}
    model, effort = data.get("model"), data.get("reasoning_effort")
    if model is not None and (not isinstance(model, str) or not model or not model.isprintable()
                              or any(c.isspace() for c in model)):
        raise ValueError("角色模型名称无效。")
    if effort is not None and effort not in REASONING_EFFORTS:
        raise ValueError("角色推理强度无效。")
    return Role(name, prompt, readonly, tuple(sorted(tools)), model, effort, data.get("max_model_requests"),
                data.get("max_tool_calls"), str(path) if path else "builtin")


def schema(config, parameters):
    names = role_names(config)
    properties = parameters["properties"]
    if names:
        properties["role"]["enum"] = names
    else:
        del properties["role"]
