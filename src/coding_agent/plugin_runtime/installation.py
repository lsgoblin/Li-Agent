"""A namespace is an import convenience, never a search path for add-ons."""

from importlib.machinery import PathFinder
from pathlib import Path
import sys


INSTALL = Path(__file__).resolve().parents[1]


def verify_installation():
    """Check again on use. Namespace locations change when sys.path changes."""
    root = sys.modules["coding_agent"]
    check_loaded(_CORE)
    initializer = INSTALL / "__init__.py"
    expected = str(initializer) if initializer.is_file() else None
    if root.__spec__.origin != expected or set(map(Path, root.__path__)) != {INSTALL}:
        raise ValueError("coding_agent 安装来源冲突，请在独立环境安装单一版本")


def source_module(path, root=INSTALL):
    """Derive an exact import and search path from a verified file, never vice versa."""
    path = Path(path)
    package = path.name == "__init__.py"
    target = path.parent if package else path.with_suffix("")
    name = ".".join(("coding_agent", *target.relative_to(root).parts))
    return name, str(path), str(target) if package else None


def check_loaded(modules):
    for name, origin, directory in modules:
        if name not in sys.modules:
            continue
        module = sys.modules[name]
        spec = getattr(module, "__spec__", None)
        if (getattr(module, "__file__", None) != origin or getattr(spec, "origin", None) != origin
                or spec.name != name or directory and (
                    tuple(getattr(module, "__path__", ())) != (directory,)
                    or tuple(spec.submodule_search_locations or ()) != (directory,))):
            raise ValueError(f"{name} 已载入模块来源无效")


def verify_import(modules):
    """Resolve each parent and sibling without importing any package initializer."""
    verify_installation()
    check_loaded(modules)
    for name, origin, directory in modules:
        if name in sys.modules:
            continue
        parent = Path(directory or origin).parent
        spec = PathFinder.find_spec(name, [str(parent)])
        if spec is None or spec.origin != origin:
            raise ValueError(f"{name} 安装来源无效")


_CORE = tuple(source_module(INSTALL / path) for path in (
    "host/__init__.py", "host/version.py", "plugin_runtime/__init__.py", "plugin_runtime/installation.py",
    "sdk.py", "__main__.py",
))


def verify_bootstrap():
    """Reject redirected core files and foreign modules even if loaded before discovery."""
    verify_installation()
    for _, origin, _ in _CORE:
        path = Path(origin)
        if not path.is_file() or path.resolve() != path:
            raise ValueError("coding_agent 安装不完整或发生重定向")
    for name, module in tuple(sys.modules.items()):
        if not name.startswith(("coding_agent.host.", "coding_agent.plugin_runtime.")):
            continue
        path = INSTALL.joinpath(*name.split(".")[1:])
        source = path / "__init__.py" if hasattr(module, "__path__") else path.with_suffix(".py")
        check_loaded((source_module(source),))
