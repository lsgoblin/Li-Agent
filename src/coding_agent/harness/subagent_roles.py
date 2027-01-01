"""子会话端点、权限和历史绑定核验。"""

from dataclasses import replace

from agent_ai.types import REASONING_EFFORTS
from coding_agent.plugin_runtime.interfaces import interface
from coding_agent.host.policy import selected
from coding_agent.host.config import SubagentProfile


def role_names(config):
    return interface("builtin.subagent").role_names(config)


def load_role(config, name):
    return interface("builtin.subagent").load_role(config, name)


def check_model(config, name, parent_endpoint):
    if name not in config.model_catalog:
        raise ValueError("子 Agent 模型不在当前目录中。")
    config.require_credentials(name)
    target = replace(config, model=name, fallback_models=tuple(dict.fromkeys((config.model, *config.fallback_models))))
    if config.subagent_models is not None:
        if name not in config.subagent_models:
            raise ValueError("模型未获 subagentModels 授权。")
    elif target.endpoint_id != parent_endpoint:
        raise ValueError("跨服务商委派须先在用户设置 subagentModels 授权目标模型。")
    return target


def resolve(config, *, role=None, model=None, saved=None):
    """只在新建时选择模型。恢复时重新加载角色并核对原端点与定义。"""
    if not config._delegated_from or not selected(config, "builtin.subagent"):
        raise ValueError("当前宿主不允许子 Agent。")
    if saved is not None:
        role, model = saved["role"], saved["model"]
    definition = load_role(config, role) if role else None
    preferred = definition.model if definition else None
    source = "role" if preferred else "parent"
    if saved is not None:
        source = saved["source"]
    elif model:
        source = "explicit"
    parent_endpoint = saved["parent_endpoint"] if saved else config.endpoint_id
    target = check_model(config, model or preferred or config.model, parent_endpoint)
    effort = saved["effort"] if saved else (definition and definition.effort) or target.reasoning_effort
    profile = target.model_profiles.get(target.model)
    if effort is not None and (target.protocol not in ("openai", "responses")
                               or effort not in REASONING_EFFORTS
                               or profile and profile.reasoning_efforts is not None and effort not in profile.reasoning_efforts):
        raise ValueError("所选模型不支持该角色的推理强度。")
    binding = dict(role=role, digest=definition.digest() if definition else None,
                   model=target.model, endpoint=target.endpoint_id, parent_endpoint=parent_endpoint,
                   source=source, effort=effort)
    if saved is not None and saved != binding:
        raise ValueError("角色定义或模型端点已变化，请核对后新建子会话。")
    tools = target._delegated_tools
    if definition:
        tools = tuple(t for t in tools if t in definition.tools)
        if definition.read_only:
            target = replace(target, permission_limit="read-only")
    child = SubagentProfile(binding, definition.prompt if definition else None,
                            definition.max_model_requests if definition else None,
                            definition.max_tool_calls if definition else None)
    return replace(target, child_profile=child, _delegated_tools=tools)
