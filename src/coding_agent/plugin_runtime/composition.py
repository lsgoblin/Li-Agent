"""Bounded expansion of trusted, data-only plugin bundles."""

from dataclasses import dataclass
import re
import tomllib

from coding_agent.plugin_runtime.installation import INSTALL as BASE

_NAME = re.compile(r"[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)*")


def _data(path):
    try:
        if not path.is_relative_to(BASE) or path.resolve(strict=True) != path or not path.is_file():
            raise ValueError
        with path.open("rb") as f:
            raw = f.read(65537)
        if len(raw) > 65536:
            raise ValueError
        return tomllib.loads(raw.decode("utf-8"))
    except (OSError, RuntimeError, ValueError, RecursionError):
        raise ValueError(f"组合文件不存在、无效或发生重定向：{path.name}") from None


def _names(value, label):
    if not isinstance(value, (list, tuple)) or not all(
            isinstance(k, str) and len(k) <= 128 and _NAME.fullmatch(k) for k in value):
        raise ValueError(f"组合声明无效：{label}")
    return tuple(value)


@dataclass(frozen=True, slots=True)
class Mount:
    plugin_id: str
    paths: tuple[tuple[str, ...], ...]


def expand(bundles):
    known = _data(BASE / "plugins/catalog.toml")
    available = set(known["plugins"]) | set(known["services"])
    refs = {}
    budget = 4096
    cache = {}

    def visit(name, parents):
        nonlocal budget
        budget -= 1
        path = (*parents, name)
        chain = " → ".join(path)
        if name in parents:
            raise ValueError(f"组合循环：{chain}")
        if len(path) > 32 or budget < 0:
            raise ValueError(f"组合展开超限：{chain}")
        if name not in cache:
            try:
                cache[name] = _data(BASE / "bundles" / (name + ".toml"))
            except ValueError as exc:
                raise ValueError(f"{chain}：{exc}") from None
        data = cache[name]
        if data.keys() - {"plugins", "includes"}:
            raise ValueError(f"未知组合字段：{chain}")
        for child in _names(data.get("includes", ()), chain):
            visit(child, path)
        for key in _names(data.get("plugins", ()), chain):
            budget -= 1
            if budget < 0:
                raise ValueError(f"组合展开超限：{chain}")
            if key not in available:
                raise ValueError(f"组合插件不存在：{chain} → {key}")
            refs.setdefault(key, []).append(path)

    for name in _names(bundles, "bundles"):
        visit(name, ())
    return tuple(Mount(k, tuple(v)) for k, v in refs.items())
