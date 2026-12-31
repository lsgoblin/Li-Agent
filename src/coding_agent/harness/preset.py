"""预设只收紧宿主能力。会话记录组合摘要，不保存授权或插件私有配置。"""

from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
import json
from pathlib import Path
import re
import tomllib

from ..builtin.policy import selected
from ..builtin.registry import BUILTINS
from ..config import project_resource_trust, read_settings
from ..core.extensions import _extension_entry, _package_sources
from ..plugin_runtime.discovery import discover, package_id
from ..plugin_runtime.permissions import authorized


@dataclass(frozen=True)
class AgentPreset:
    name: str
    role: str | None = None
    model: str | None = None
    enabled_plugins: tuple[str, ...] | None = None
    disabled_plugins: tuple[str, ...] = ()
    allowed_tools: tuple[str, ...] | None = None
    read_only: bool = False
    plugin_config: dict = field(default_factory=dict, repr=False)
    origin: str = "builtin"


BUILTIN_PRESETS = {
    "coding": AgentPreset("coding"),
    "minimal": AgentPreset("minimal", "Read files and answer concisely.", enabled_plugins=("builtin.filesystem",),
                           allowed_tools=("read",), read_only=True),
    "review": AgentPreset("review", "Review the code. Report findings with file and line references.",
                          enabled_plugins=("builtin.review", "builtin.filesystem", "builtin.search", "builtin.skills"),
                          allowed_tools=("read", "grep", "find", "ls"), read_only=True),
}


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


def _intersection(current, requested):
    if current is None or requested is None:
        return requested if current is None else current
    return tuple(item for item in current if item in requested)


def _signature(config, preset):
    root = config._bound_root
    packages, _ = _package_sources(root, config)
    candidates, _ = discover(root, config, packages)
    entries = [(d.id, d.version) for d in BUILTINS if selected(config, d.id)]
    for key, item in sorted(candidates.items()):
        if authorized(item.descriptor, config, root):
            entries.append((key, item.descriptor.source.value, item.descriptor.version,
                            item.descriptor.capabilities, sha256(item.source).hexdigest()))
    for (directory, name), sources in sorted(packages.items()):
        entries.append((str(directory), name, [source.fingerprint for source in sources]))
    # 旧入口没有版本清单，代码热替换与失败回退仍交给扩展宿主。
    try:
        legacy, _ = _extension_entry(root, config)
    except OSError:
        legacy = None
    if legacy:
        entries.append(("project.legacy", str(legacy)))
    data = [asdict(preset), entries, config.allowed_tools, config.read_only, config.discovery_tools]
    try:
        return sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()
    except (TypeError, ValueError) as exc:
        raise ValueError("预设配置必须是 JSON 数据") from exc


def apply_preset(config, binding=None):
    if binding is not None and (not isinstance(binding, dict) or set(binding) != {"name", "digest"}):
        raise ValueError("会话预设记录无效")
    name = binding["name"] if binding else config.preset if config.preset is not None else "coding"
    if config.preset is not None and config.preset != name:
        raise ValueError("不能更换会话绑定的预设")
    preset = load_preset(config, name)
    if preset.model and preset.model not in config.model_catalog:
        raise ValueError("预设模型未在宿主配置中声明")
    model = config.model if config.preset_digest else preset.model or config.model
    required = tuple(key for key in preset.enabled_plugins or ()
                     if not key.startswith("builtin.") and key not in preset.disabled_plugins)
    result = replace(config, preset=name, preset_role=preset.role, model=model, required_plugins=required,
                     preset_plugins=_intersection(config.preset_plugins, preset.enabled_plugins),
                     disabled_plugins=tuple(dict.fromkeys((*config.disabled_plugins, *preset.disabled_plugins))),
                     allowed_tools=_intersection(config.allowed_tools, preset.allowed_tools),
                     read_only=config.read_only or preset.read_only,
                     preset_plugin_config={**config.preset_plugin_config, **preset.plugin_config})
    digest = _signature(replace(result, plan_mode=False) if result.plan_mode else result, preset)
    if (binding and digest != binding["digest"]) or (config.preset_digest and config.preset_digest != digest):
        raise ValueError("会话预设、插件版本、组合或授权已变化，请核对后新建会话")
    return replace(result, preset_digest=digest)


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
