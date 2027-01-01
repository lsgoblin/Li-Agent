"""Selection boundary for prompt templates."""

from coding_agent.plugin_runtime.interfaces import interface
from coding_agent.host.policy import selected


PROMPT_PREFIX = "/prompt:"


def discover_prompt_templates(config):
    if not selected(config, "builtin.templates"):
        return {}, []
    return interface("builtin.templates").discover(config)


def expand_prompt_input(raw: str, config) -> str:
    if not selected(config, "builtin.templates"):
        raise ValueError("未知提示模板。用 /prompts 查看可用模板。")
    return interface("builtin.templates").expand(raw, config)
