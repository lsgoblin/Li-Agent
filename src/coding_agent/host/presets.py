"""按工作区与会话选择可用预设，校验必需扩展。"""

from pathlib import Path
import re
import tomllib

from coding_agent.host.config import project_resource_trust, read_settings
from coding_agent.host.preset_binding import AgentPreset, BUILTIN_PRESETS, bind_preset
from coding_agent.plugin_runtime.discovery import package_id


def preset_roots(config):
    user = Path.home().resolve() / ".coding-agent"
    roots = [user]
    if project_resource_trust(config._bound_root, read_settings(user / "settings.json"), config.trust_project_resources):
        roots.insert(0, config._bound_workspace / ".coding-agent")
    return roots


def read_preset(roots, name):
    if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", name):
        raise ValueError("预设名称无效")
    for root in roots:
        path = root / "presets" / (name + ".toml")
        if path.resolve() != path:
            raise ValueError(f"预设路径发生重定向：{path}")
        try:
            with path.open("rb") as stream:
                data = tomllib.load(stream)
        except FileNotFoundError:
            continue
        except (ValueError, RecursionError) as exc:
            raise ValueError(f"预设格式无效：{path}") from exc
        return path, data
    return None, {}


def load_preset(config, name):
    if isinstance(name, str) and name in BUILTIN_PRESETS:
        return BUILTIN_PRESETS[name]
    path, data = read_preset(preset_roots(config), name)
    if path:
        if data.keys() - {"role", "model", "enabled_plugins", "disabled_plugins", "allowed_tools",
                          "read_only", "plugin_config"} or type(data.get("read_only", False)) is not bool:
            raise ValueError(f"预设字段或权限无效：{path}")
        for key in ("role", "model"):
            if key in data and (not isinstance(data[key], str) or not data[key].strip()):
                raise ValueError(f"{path}：{key} 必须是非空字符串")
        for key in ("enabled_plugins", "disabled_plugins", "allowed_tools"):
            if key in data:
                values = data[key]
                if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
                    raise ValueError(f"{path}：{key} 必须是名称列表")
                data[key] = tuple(values)
        return AgentPreset(name, origin=str(path), **data)
    raise ValueError(f"预设不存在或项目未受信：{name}")


def apply_preset(config, binding=None):
    if binding is not None and (not isinstance(binding, dict) or set(binding) != {"name", "digest"}):
        raise ValueError("会话预设记录无效")
    name = binding["name"] if binding else config.preset if config.preset is not None else "coding"
    if config.preset is not None and config.preset != name:
        raise ValueError("不能更换会话绑定的预设")
    return bind_preset(config, load_preset(config, name), binding)


def check_required(config, extensions):
    if not config.required_plugins:
        return
    loaded = set()
    for runtime in extensions._runtimes():
        if runtime.descriptor:
            loaded.add(runtime.descriptor.id)
        elif runtime.package_key:
            loaded.add(package_id(runtime.package_key[1]))
        elif runtime.module_name:
            loaded.add("project.legacy")
    missing = set(config.required_plugins) - loaded
    if missing:
        raise ValueError("预设必需插件不可用：" + ", ".join(sorted(missing)))


def session_binding(config):
    return {"name": config.preset, "digest": config.preset_digest}
