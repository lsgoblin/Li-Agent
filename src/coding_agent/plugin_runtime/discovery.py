"""读取静态清单，不导入候选入口。"""

from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path

from ..builtin.registry import BUILTINS
from ..core.packages import MAX_EXTENSION_BYTES
from .types import PluginDescriptor, PluginSource, parse_descriptors


@dataclass(frozen=True)
class Candidate:
    descriptor: PluginDescriptor
    entry: Path
    source: bytes


def selected(config, plugin_id):
    if config.plan_mode and not plugin_id.startswith("builtin."):
        return False
    if plugin_id in config.disabled_plugins or any(
        ids is not None and plugin_id not in ids for ids in (config.preset_plugins, config.enabled_plugins)
    ):
        return False
    if plugin_id == "builtin.mcp":
        from ..builtin.mcp import enabled
        return enabled(config)
    if plugin_id in ("builtin.web_fetch", "builtin.web_search", "builtin.browser"):
        from .network import enabled
        return enabled(config, plugin_id)
    if plugin_id in ("builtin.todo", "builtin.memory") and config.preset_plugins is None and config.enabled_plugins is None:
        return False
    if plugin_id == "builtin.memory":
        from ..builtin.memory import granted
        return granted(config)
    return True


def package_id(name):
    return "package.p-" + name


def _read(path, boundary, limit):
    if path.resolve(strict=True) != path or not path.is_relative_to(boundary) or not path.is_file():
        raise ValueError("入口或清单越界、为链接或不是普通文件")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("入口或清单超过大小限制")
    return data


def discover(root, config, package_keys=()):
    candidates, diagnostics = [], []
    ids = Counter(d.id for d in BUILTINS)
    ids.update(package_id(name) for _, name in package_keys)
    ids["project.legacy"] += 1
    for base, origin in ((Path.home().resolve(), PluginSource.USER), (root, PluginSource.PROJECT)):
        directory = base / ".coding-agent/plugins"
        try:
            if directory.resolve() != directory:
                raise ValueError("插件目录越界")
            paths = sorted(directory.iterdir())
        except FileNotFoundError:
            continue
        except (OSError, RuntimeError, ValueError):
            diagnostics.append((directory, "插件目录无法读取或越界"))
            continue
        for path in paths:
            try:
                if path.is_dir():
                    manifest, entry = path / "plugin.json", path / "plugin.py"
                elif path.suffix == ".py":
                    manifest, entry = path.with_suffix(".json"), path
                else:
                    continue
                data = json.loads(_read(manifest, directory, 65536).decode("utf-8"))
                desc, = parse_descriptors([(origin, data)])
                if desc.id.split(".")[0] == "package":
                    raise ValueError("package 命名空间保留给已安装包")
                ids[desc.id] += 1
                source = _read(entry, directory, MAX_EXTENSION_BYTES)
                candidates.append(Candidate(desc, entry, source))
            except (OSError, RuntimeError, ValueError, RecursionError) as exc:
                reason = str(exc) if type(exc) is ValueError else type(exc).__name__
                diagnostics.append((path, f"插件清单或入口无效：{reason}"))
    accepted = {}
    for item in candidates:
        key = item.descriptor.id
        if ids[key] > 1:
            diagnostics.append((item.entry, f"重复插件 ID：{key}"))
        elif selected(config, key):
            accepted[key] = item
    return accepted, diagnostics
