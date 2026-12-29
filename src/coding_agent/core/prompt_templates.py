"""Discover trusted Markdown prompt templates and expand an explicit invocation."""

import re
import shlex
from pathlib import Path

import yaml

from coding_agent.config import Config, project_resource_trust, project_root, read_settings

from .packages import resource_dirs
from .skills import split_skill

PROMPT_PREFIX = "/prompt:"
_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]*")
_PLACEHOLDER = re.compile(
    r"\$\{(?P<target>[1-9][0-9]*|@|ARGUMENTS):-(?P<default>[^}]*)\}"
    r"|\$\{@:(?P<start>[1-9][0-9]*)(?::(?P<length>[0-9]+))?\}"
    r"|\$(?P<simple>[1-9][0-9]*|@|ARGUMENTS\b)"
)
_MAX_BYTES = 64 * 1024


def _scan(directory: Path, diagnostics: list[str]) -> dict[str, Path]:
    try:
        resolved = directory.resolve()
        files = sorted(resolved.iterdir())
    except FileNotFoundError:
        return {}
    except (OSError, RuntimeError) as exc:
        diagnostics.append(f"提示模板目录无法读取：{directory}（{type(exc).__name__}）")
        return {}

    templates = {}
    for file in files:
        if file.suffix != ".md" or not _NAME.fullmatch(file.stem):
            continue
        name = file.stem.lower()
        try:
            target = file.resolve()
            if not target.is_relative_to(resolved):
                diagnostics.append(f"提示模板文件越界：{file}")
                continue
            if not target.is_file():
                continue
        except (OSError, RuntimeError) as exc:
            diagnostics.append(f"提示模板文件无法读取：{file}（{type(exc).__name__}）")
            continue
        if name in templates:
            diagnostics.append(f"同名 {PROMPT_PREFIX}{name}：使用 {templates[name]}，忽略 {file}。")
            continue
        templates[name] = target
    return templates


def _merge(templates: dict[str, Path], found: dict[str, Path], diagnostics: list[str], source: str) -> None:
    for name, path in found.items():
        if name in templates and templates[name] != path:
            diagnostics.append(f"同名 {PROMPT_PREFIX}{name}：使用 {templates[name]}，忽略 {path}（{source}）。")
            continue
        templates[name] = path


def _discover(anchor: Path, diagnostics: list[str], *, excluded: Path | None = None) -> dict[str, Path]:
    directory = anchor / ".coding-agent/prompts"
    try:
        resolved = directory.resolve()
        if not resolved.is_relative_to(anchor):
            diagnostics.append(f"提示模板目录越界：{directory}")
            return {}
        if excluded is not None and resolved != directory and resolved.is_relative_to(excluded):
            diagnostics.append(f"提示模板目录位于未信任项目内：{directory}")
            return {}
    except (OSError, RuntimeError) as exc:
        diagnostics.append(f"提示模板目录无法读取：{directory}（{type(exc).__name__}）")
        return {}
    return _scan(directory, diagnostics)


def _package_templates(root: Path, diagnostics: list[str], source: str) -> dict[str, Path]:
    templates: dict[str, Path] = {}
    for directory in resource_dirs(root, "prompts"):
        _merge(templates, _scan(directory, diagnostics), diagnostics, source)
    return templates


def discover_prompt_templates(config: Config) -> tuple[dict[str, Path], list[str]]:
    from ..builtin.contributions import discover_resource
    return discover_resource(config, "builtin.templates", _scan_templates, ({}, []))


def _scan_templates(config: Config) -> tuple[dict[str, Path], list[str]]:
    home = Path.home().resolve()
    workspace = Path(config.workspace).resolve()
    diagnostics: list[str] = []
    if workspace == home:
        templates: dict[str, Path] = {}
        _merge(templates, _discover(home, diagnostics), diagnostics, "用户本地")
        _merge(templates, _package_templates(home / ".coding-agent/packages", diagnostics, "用户包"),
               diagnostics, "用户包")
        return templates, diagnostics
    root = project_root(workspace)
    settings = read_settings(home / ".coding-agent/settings.json")
    trusted = project_resource_trust(root, settings, config.trust_project_resources)
    user_local = _discover(home, diagnostics, excluded=None if trusted else root)
    user_packages = _package_templates(home / ".coding-agent/packages", diagnostics, "用户包")
    if not trusted:
        templates = {}
        _merge(templates, user_local, diagnostics, "用户本地")
        _merge(templates, user_packages, diagnostics, "用户包")
        return templates, diagnostics
    # 跨作用域按手册合并：可信项目本地 > 可信项目包 > 用户本地 > 用户包。
    templates = {}
    _merge(templates, _discover(workspace, diagnostics), diagnostics, "项目本地")
    _merge(templates, _package_templates(root / ".coding-agent/packages", diagnostics, "项目包"),
           diagnostics, "项目包")
    _merge(templates, user_local, diagnostics, "用户本地")
    _merge(templates, user_packages, diagnostics, "用户包")
    return templates, diagnostics


def expand_prompt_input(raw: str, config: Config) -> str:
    invocation, *args = raw.strip().split(maxsplit=1)
    name = invocation[len(PROMPT_PREFIX):].lower()
    templates, _ = discover_prompt_templates(config)
    if name not in templates:
        raise ValueError(f"未知提示模板：{invocation}。用 /prompts 查看可用模板。")

    lexer = shlex.shlex(args[0] if args else "", posix=True)
    lexer.whitespace_split = True
    lexer.commenters = lexer.escape = ""
    try:
        arguments = list(lexer)
    except ValueError as exc:
        raise ValueError(f"{invocation} 的参数引号未闭合。") from exc

    path = templates[name]
    try:
        with path.open("rb") as stream:
            data = stream.read(_MAX_BYTES + 1)
        if len(data) > _MAX_BYTES:
            raise ValueError(f"提示模板超过 {_MAX_BYTES} 字节：{path}")
        text = data.decode("utf-8-sig")
        _, body = split_skill(text)
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ValueError(f"提示模板读取失败：{path}（{type(exc).__name__}）") from exc
    if "\x00" in body:
        raise ValueError(f"提示模板必须是文本：{path}")

    def argument(target: str) -> str:
        if target in ("@", "ARGUMENTS"):
            return " ".join(arguments)
        index = int(target) - 1
        return arguments[index] if index < len(arguments) else ""

    def replace(match: re.Match[str]) -> str:
        if target := match["target"]:
            return argument(target) or match["default"]
        if start := match["start"]:
            index = int(start) - 1
            length = match["length"]
            stop = index + int(length) if length is not None else None
            return " ".join(arguments[index:stop])
        target = match["simple"]
        value = argument(target)
        if target.isdigit() and not value:
            raise ValueError(f"{invocation} 缺少第 {target} 个参数。")
        return value

    expanded = _PLACEHOLDER.sub(replace, body).strip()
    if not expanded:
        raise ValueError(f"{invocation} 展开后为空。")
    return expanded
