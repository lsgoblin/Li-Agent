"""Installed candidates use the same descriptors and registration gate as local plugins."""

from dataclasses import dataclass
from hashlib import sha256
from importlib import import_module
from pathlib import Path
import tomllib

from .manifest import ROOT, Manifest, directory, installed_bytes, read_manifest


def _snapshot(key):
    path = directory(key)
    for parent in (path, *path.parents):
        if parent == ROOT.parent:
            break
        if installed_bytes(parent / "__init__.py").strip() and parent != ROOT:
            raise ValueError(f"{key} 插件包初始化文件必须为空")
    return sha256(installed_bytes(path / "plugin.py", 1048576)).digest()


@dataclass(frozen=True)
class Installed:
    manifest: Manifest
    fingerprint: bytes

    @property
    def descriptor(self):
        return self.manifest.descriptor

    def check(self):
        key = self.descriptor.id
        if (_snapshot(key) != self.fingerprint
                or read_manifest(key, service=bool(self.manifest.provides)) != self.manifest):
            raise ValueError(f"{key} 安装来源已变化")

    def module(self):
        key = self.descriptor.id
        self.check()
        name = "coding_agent.plugins." + key.removeprefix("builtin.") + ".plugin"
        module = import_module(name)
        if Path(getattr(module, "__file__", "") or "") != directory(key) / "plugin.py":
            raise ValueError(f"{key} 入口来源无效")
        self.check()
        return module

    def load(self):
        return self.module().register


def assembly():
    table = tomllib.loads(installed_bytes(ROOT / "catalog.toml").decode("utf-8"))
    if table.keys() - {"operations"} != {"plugins", "services"}:
        raise ValueError("发行包插件目录字段无效")
    operations = table.get("operations", {})
    if not isinstance(operations, dict) or any(
            grant not in ("plan", "metrics", "preset.review", "files", "shell", "search",
                          "project", "local", "delegate", "role", "catalog") for grant in operations.values()):
        raise ValueError("宿主操作授权无效")
    return table


def installed():
    table = assembly()
    table.pop("operations", None)
    accepted, issues = {}, {}
    for group, keys in table.items():
        if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
            raise ValueError("发行包插件目录无效")
        for key in keys:
            if key in accepted or key in issues:
                raise ValueError(f"重复插件 ID：{key}")
            try:
                manifest = read_manifest(key, service=group == "services")
                accepted[key] = Installed(manifest, _snapshot(key))
            except (ValueError, OSError, RuntimeError):
                issues[key] = f"{key} 清单、入口或安装来源无效"
    return accepted, issues
