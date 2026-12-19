"""按轮次的实际能力渲染同一份预览、请求和计量输入。"""

from functools import partial
import inspect

from ..builtin import coding
from ..builtin.registry import BUILTINS
from ..core.prompt import project_rules
from ..core.skills import format_skills
from ..plugin_runtime import PluginContext, register_plugins
from ..plugin_runtime.discovery import selected
from ..plugin_runtime.registry import Registration
from .registry import PromptRegistry
from .runtime import Environment


def build_preview(workspace, tool_names, bash_path, input_budget, catalog=None, *, config=None,
                  tool_info=None, extensions=None, scoped=False):
    registry = PromptRegistry()
    env = Environment(workspace, tuple(tool_names))
    if config is not None and config.preset_role:
        registry.add("host", "role", config.preset_role, order=10)
    elif config is None or selected(config, "builtin.coding"):
        descriptor = next(item for item in BUILTINS if item.id == "builtin.coding")
        register_plugins([(descriptor, coding.register)], context_factory=lambda d: PluginContext(
            d, prompts=Registration(partial(registry.add, d.id))))
    if config is not None:
        from ..builtin.registry import register_prompts
        register_prompts(registry, config, env.tools)
    registry.add("host", "environment", env.render(bash_path), order=20)
    for name in env.tools:
        info = (tool_info or {}).get(name)
        text = f"{name}: {info.summary} {info.guidance}".rstrip() if info else name
        registry.add(info.source if info else "host", "tool:" + name, text, order=30)
    if scoped:
        registry.add("host", "scope", "用户限定仅在工作区内写入。脚本、重定向、缓存、临时文件和清理也必须在工作区内，禁止写入 /tmp。",
                     order=40)
    from ..core.extensions import extensions_authorized
    if extensions is not None and extensions_authorized(extensions, config):
        for runtime in extensions._runtimes():
            for prompt in tuple(runtime.prompts.values()):
                if not set(prompt.requires).issubset(env.tools):
                    continue
                try:
                    text = prompt.content(env) if callable(prompt.content) else prompt.content
                    if inspect.iscoroutine(text):
                        text.close()
                    if not isinstance(text, str) or not text.strip():
                        raise ValueError("提示段必须是非空文本")
                    registry.add(runtime.descriptor.id, prompt.name, text, order=prompt.order)
                except (Exception, SystemExit) as exc:
                    runtime.diagnostics.append(runtime._warning(f"提示段渲染失败：{type(exc).__name__}"))
    rules, paths = project_rules(workspace, input_budget)
    for path, text in zip(paths, rules, strict=True):
        registry.add(path, "rules", text, order=200, category="rules")
    if catalog is not None and "read" in env.tools:
        directory = format_skills(catalog)
        if directory:
            registry.add("builtin.skills", "catalog", directory, order=210, category="skills")
    return registry.render(paths)
