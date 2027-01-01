"""Revalidate saved workspace, parent authority, preset and endpoint before use."""

from dataclasses import replace

from coding_agent.harness import delegation, subagent_roles
from coding_agent.harness.preset import apply_preset
from coding_agent.harness.workspace import bind_workspace
from .config import Config


def bind_session(config: Config, header: dict) -> Config:
    config = bind_workspace(config, header.get("workspace") or config.workspace)
    config = config.with_session_plan(header.get("plan_mode", False))
    config = apply_preset(config, header.get("preset"))
    config = delegation.restore(config, header)
    model, endpoint = header.get("selected_model"), header.get("endpoint_id")
    if profile := header.get("child_profile"):
        if model != profile["model"] or endpoint != profile["endpoint"]:
            raise ValueError("子会话绑定与模型记录不匹配。")
        return subagent_roles.resolve(config, saved=profile)
    if (header.get("delegated_from") and config.subagent_models is not None
            and (model or config.model) not in config.subagent_models):
        raise ValueError("子会话模型已不在 subagentModels 授权范围。")
    if config.providers and not endpoint:
        raise ValueError("旧会话未绑定端点，请用 /model 选择并确认历史传输。")
    if model is None:
        if endpoint and config.endpoint_id != endpoint:
            raise ValueError("会话服务商端点或协议已变更，请用 /model 重新确认历史传输。")
        return config
    if model not in config.model_catalog:
        raise ValueError("会话所选模型不在当前配置中，请配置 AGENT_FALLBACK_MODELS 或用户设置 models，再用 /model 重新选择。")
    # 旧单端点的默认模型可能只存在于 config.model。父级切换后仍需从目录核对子模型。
    target = replace(config, model=model, fallback_models=tuple(dict.fromkeys((config.model, *config.fallback_models))))
    if endpoint and target.endpoint_id != endpoint:
        raise ValueError("会话服务商端点或协议已变更，请用 /model 重新确认历史传输。")
    return target
