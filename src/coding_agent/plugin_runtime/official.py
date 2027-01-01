"""Installed candidates use the same descriptors and registration gate as local plugins."""

from dataclasses import dataclass, field
from hashlib import sha256
from importlib import import_module
import os
from pathlib import Path
import stat
import tomllib

from .installation import check_loaded, source_module, verify_import, verify_installation
from .manifest import ROOT, Manifest, directory, installed_bytes, parse_manifest


_FLAGS = (os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
          | getattr(os, "O_NONBLOCK", 0))


def _identity(path, kind, size=None):
    info = os.lstat(path)
    if (not kind(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or size is not None and info.st_size != size):
        raise ValueError("安装来源发生重定向或文件类型无效")
    return info.st_dev, info.st_ino


@dataclass(frozen=True)
class _File:
    path: str
    identity: tuple[int, int]
    data: bytes = field(repr=False)

    @classmethod
    def read(cls, path, limit=65536):
        return cls(str(path), _identity(path, stat.S_ISREG), installed_bytes(path, limit))

    def matches(self):
        if _identity(self.path, stat.S_ISREG, len(self.data)) != self.identity:
            return False
        # An unchanged regular file of length zero has exactly one possible byte sequence.
        if not self.data:
            return True
        fd = os.open(self.path, _FLAGS)
        try:
            info = os.fstat(fd)
            return (stat.S_ISREG(info.st_mode) and (info.st_dev, info.st_ino) == self.identity
                    and info.st_size == len(self.data) and os.read(fd, len(self.data) + 1) == self.data)
        finally:
            os.close(fd)


def _modules(path):
    return tuple(sorted(name for name in os.listdir(path) if name.endswith(".py")))


@dataclass(frozen=True)
class _Source:
    manifest: Manifest
    fingerprint: bytes
    directories: tuple[tuple[str, tuple[int, int]], ...]
    modules: tuple[tuple[str, tuple[str, ...]], ...]
    files: tuple[_File, ...]
    imports: tuple[tuple[str, str, str | None], ...]

    def matches(self):
        verify_installation()
        check_loaded(self.imports)
        return (all(_identity(path, stat.S_ISDIR) == identity for path, identity in self.directories)
                and all(_modules(path) == names for path, names in self.modules)
                and all(file.matches() for file in self.files))


def _snapshot(key, *, service):
    path = directory(key)
    directories = tuple((str(p), _identity(p, stat.S_ISDIR)) for p in (*reversed(path.parents), path))
    declaration = _File.read(path / "plugin.toml")
    manifest = parse_manifest(key, declaration.data, service=service)
    entry = _File.read(path / "plugin.py", 1048576)
    files = [declaration, entry]
    modules = []
    # Include sibling implementations and shared modules such as model/adapters.py.
    for parent in (path, *path.parents):
        initializer = _File.read(parent / "__init__.py")
        files.append(initializer)
        if parent != ROOT and initializer.data.strip():
            raise ValueError(f"{key} 插件包初始化文件必须为空")
        names = _modules(parent)
        modules.append((str(parent), names))
        for name in names:
            if name != "__init__.py" and parent / name != path / "plugin.py":
                files.append(_File.read(parent / name, 1048576))
        if parent == ROOT:
            break
    imports = tuple(source_module(f.path, ROOT.parent) for f in files if f.path.endswith(".py"))
    return _Source(manifest, sha256(entry.data).digest(), directories, tuple(modules), tuple(files), imports)


@dataclass(frozen=True)
class Installed:
    manifest: Manifest
    fingerprint: bytes
    _source: _Source | None = field(default=None, repr=False, compare=False)

    @property
    def descriptor(self):
        return self.manifest.descriptor

    def check(self):
        source = self._source
        try:
            if (source is not None and source.manifest is self.manifest
                    and source.fingerprint == self.fingerprint and source.matches()):
                return
        except (OSError, ValueError):
            pass
        raise ValueError(f"{self.descriptor.id} 安装来源已变化")

    def module(self):
        key = self.descriptor.id
        self.check()
        name = "coding_agent.plugins." + key.removeprefix("builtin.") + ".plugin"
        verify_import(self._source.imports)
        module = import_module(name)
        if Path(getattr(module, "__file__", "") or "") != directory(key) / "plugin.py":
            raise ValueError(f"{key} 入口来源无效")
        self.check()
        return module

    def load(self):
        return self.module().register


def assembly():
    verify_installation()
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
                source = _snapshot(key, service=group == "services")
                accepted[key] = Installed(source.manifest, source.fingerprint, source)
            except (ValueError, OSError, RuntimeError):
                issues[key] = f"{key} 清单、入口或安装来源无效"
    return accepted, issues
