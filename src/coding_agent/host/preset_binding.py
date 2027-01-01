"""预设的定义与绑定。只应用宿主已验证的预设，不从项目加载入口。"""

from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
import json

from coding_agent.host.policy import selected
from coding_agent.host.catalog import PACKAGES, ordered, validate_selection
from coding_agent.host.compatibility import SERVICES
from coding_agent.plugin_runtime.discovery import discover
from coding_agent.host.permissions import authorized
from coding_agent.host.extensions import _extension_entry, _package_sources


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


def _intersection(current, requested):
    if current is None or requested is None:
        return requested if current is None else current
    return tuple(item for item in current if item in requested)


def _signature(config, preset):
    validate_selection(config)
    root = config._bound_root
    packages, _ = _package_sources(root, config)
    candidates, _ = discover(root, config, packages)
    entries = [(d.id, d.version) for d in ordered(config) if selected(config, d.id)]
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
    # 已发布的内置组合沿用旧摘要。宿主注入的实现必须按稳定标识绑定会话。
    profile = getattr(config, "harness", None)
    if profile:
        # Bind new service implementations even when selected implicitly as the sole candidate.
        changes = []
        choices = dict(profile.bindings)
        for key, item in PACKAGES.items():
            if key in config.disabled_plugins or not profile.includes(key):
                continue
            for service in item.manifest.provides:
                name = service.split("@")[0]
                if choices.get(name, key) == key and (key not in SERVICES or item.descriptor.version != "0.1.0b1"):
                    changes.append((key, item.descriptor.version, service))
        if changes:
            data.append(sorted(changes))
    if profile and profile.providers:
        data.append([sorted(profile.bindings),
                     sorted((p.plugin_id, p.name, p.version, p.scope, p.requires, p.optional)
                            for p in profile.providers)])
    try:
        return sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()
    except (TypeError, ValueError) as exc:
        raise ValueError("预设配置必须是 JSON 数据") from exc


def bind_preset(config, preset, binding=None):
    name = preset.name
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
