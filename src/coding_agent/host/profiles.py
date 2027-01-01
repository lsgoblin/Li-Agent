"""Only the user or an explicit invocation can select a service profile."""

import tomllib
from contextvars import ContextVar
from pathlib import Path

from coding_agent.plugin_runtime.composition import BASE, _data
from coding_agent.plugin_runtime.profile import HarnessProfile, _identifier

# A CLI invocation owns its override. A project and its .env cannot select Python entry points.
requested_profile: ContextVar[str | None] = ContextVar("requested_profile", default=None)


def read_profile(name: str | None) -> HarnessProfile:
    """User settings take precedence over installed templates. No dynamic entry paths."""
    if name is None:
        return HarnessProfile()
    _identifier(name)
    path = Path.home() / ".coding-agent" / "profiles.toml"
    template = BASE / "profiles" / (name + ".toml")
    if (not path.exists() and not path.is_symlink() and not path.parent.is_symlink()
            and template.is_file()):
        return _profile(name, _data(template))
    try:
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
            raise ValueError("启动组合文件缺失或路径发生重定向")
        with path.open("rb") as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            raise ValueError("组合文件过大")
        data = tomllib.loads(raw.decode("utf-8"))["profile"][name]
    except (OSError, KeyError, TypeError, ValueError, RecursionError) as exc:
        raise ValueError(f"无法读取启动组合 {name}，请检查用户目录中的 profiles.toml") from exc
    return _profile(name, data)


def _profile(name, data):
    allowed = {"bundles", "entry", "loop", "session_store", "tools", "context", "preset", "models"}
    if not isinstance(data, dict) or data.keys() - allowed:
        raise ValueError("启动组合字段无效")
    models = data.get("models", {})
    if not isinstance(models, dict) or "preset" in data and not isinstance(data["preset"], str):
        raise ValueError("组合的 models 或 preset 无效")
    if models.keys() - {"openai", "responses", "anthropic", "gemini"}:
        raise ValueError("组合含有未知模型协议")
    choices = [(k, v) for k, v in data.items() if k not in {"models", "preset", "bundles"}]
    choices.extend(("model." + _identifier(k), v) for k, v in models.items())
    if not all(_identifier(v).startswith("builtin.") for _, v in choices):
        raise ValueError("用户组合只能选择内置服务")
    bundles = data.get("bundles")
    if bundles is not None and not isinstance(bundles, list):
        raise ValueError("组合包必须是名称列表")
    return HarnessProfile(name=name, bindings=tuple(choices), preset=data.get("preset"),
                          bundles=tuple(bundles) if bundles is not None else None)
