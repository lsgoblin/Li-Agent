"""最小可执行项目扩展：仅在用户显式授信后从项目根加载。

扩展是用户主动授信的本地 Python 代码，在宿主进程内运行，不提供沙箱。
默认、项目设置、路径链接、跨项目单次信任或恢复/切换都不会触发加载。
"""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from dataclasses import dataclass
from pathlib import Path

from agent_core.tools import ToolRegistry

from coding_agent.config import (
    Config, project_extension_trust, project_root, read_settings,
)

EXTENSION_RELATIVE = Path(".coding-agent/extensions/extension.py")
MAX_EXTENSION_BYTES = 256 * 1024


@dataclass(frozen=True)
class ExtensionDiagnostic:
    kind: str
    path: Path
    message: str


def format_extension_diagnostic(diagnostic: ExtensionDiagnostic) -> str:
    return f"{diagnostic.kind}: {diagnostic.path}: {diagnostic.message}"


def _diagnostic(kind: str, path: Path, message: str) -> ExtensionDiagnostic:
    return ExtensionDiagnostic(kind, Path(path), message)


def _trust(root: Path, config: Config) -> tuple[bool, ExtensionDiagnostic | None]:
    path = Path.home() / ".coding-agent/settings.json"
    try:
        return project_extension_trust(root, read_settings(path), config.trust_project_extensions), None
    except ValueError:
        return False, _diagnostic("warning", path, "用户信任设置无法读取，按未授权处理")


def _import(entry: Path):
    name = "_coding_agent_project_extension_" + hashlib.sha256(
        str(entry).encode("utf-8")).hexdigest()[:16]
    module = sys.modules.get(name)
    if module is not None:
        return module, None
    try:
        spec = importlib.util.spec_from_file_location(name, entry)
    except (ValueError, OSError):
        spec = None
    if spec is None or spec.loader is None:
        return None, _diagnostic("warning", entry, "无法创建扩展加载器，已跳过")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        sys.modules.pop(name, None)
        return None, _diagnostic("warning", entry, f"扩展加载失败：{type(exc).__name__}，已跳过")
    return module, None


def load_project_extensions(
    registry: ToolRegistry, config: Config, *, workspace: str | Path | None = None,
) -> tuple[ExtensionDiagnostic, ...]:
    """把已授信项目根内的扩展注册到 registry；失败只产生诊断，不影响基础工具。"""
    workspace_path = Path(workspace if workspace is not None else config.workspace).resolve()
    root = project_root(workspace_path)
    declared = root / EXTENSION_RELATIVE
    if not declared.exists() and not declared.is_symlink():
        if declared.parent.is_dir():
            return (_diagnostic("warning", declared, "扩展入口缺失，已跳过"),)
        return ()
    entry = declared.resolve()
    if not entry.is_relative_to(root):
        return (_diagnostic("warning", declared, "扩展入口解析后超出项目根，已拒绝加载"),)
    if not entry.is_file():
        return (_diagnostic("warning", declared, "扩展入口必须是文件，已跳过"),)
    trusted, problem = _trust(root, config)
    if not trusted:
        message = "项目扩展未获信任，未加载；可使用 --trust-project-extensions 或 trust-extensions --allow"
        return (problem, _diagnostic("info", root, message)) if problem else (
            _diagnostic("info", root, message),)
    try:
        size = entry.stat().st_size
    except OSError:
        return (_diagnostic("warning", entry, "无法读取扩展入口，已跳过"),)
    if size > MAX_EXTENSION_BYTES:
        return (_diagnostic("warning", entry, f"扩展入口超过 {MAX_EXTENSION_BYTES} 字节，已跳过"),)
    module, error = _import(entry)
    if error is not None:
        return (error,)
    register = getattr(module, "register", None)
    if not callable(register):
        return (_diagnostic("warning", entry, "扩展缺少 register(registry) 入口，已跳过"),)
    scratch = ToolRegistry()
    try:
        register(scratch)
    except Exception as exc:
        return (_diagnostic("warning", entry, f"扩展注册失败：{type(exc).__name__}，已跳过"),)
    diagnostics = []
    loaded = []
    for name in scratch.names():
        try:
            registry.register(scratch.get(name))
        except ValueError:
            diagnostics.append(_diagnostic("warning", entry, f"扩展工具与现有工具重名：{name}，已跳过"))
        else:
            loaded.append(name)
    if not loaded:
        diagnostics.append(_diagnostic("warning", entry, "扩展未注册任何工具"))
        return tuple(diagnostics)
    diagnostics.append(_diagnostic("info", entry, f"已加载项目扩展：{'、'.join(loaded)}"))
    return tuple(diagnostics)
