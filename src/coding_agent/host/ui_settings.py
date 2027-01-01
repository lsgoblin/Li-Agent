"""终端主题、快捷键与展示定制，以及它们的信任读取与安全回退。

设置来自用户 ``~/.coding-agent/settings.json`` 与可信项目
``.coding-agent/settings.json`` 的 ``ui`` 子节。读取沿用项目资源信任
（``config.project_resource_trust``，与提示模板一致）；项目未获信任时不读取
项目 ``ui``。任何单字段错误都回退到可用默认并留下诊断，不抛异常中断启动，
使错误配置仍保留一个可工作的主题与快捷键，修正后可由 ``/reload`` 恢复。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from pathlib import Path
import json

from coding_agent.host.config import (
    Config,
    project_resource_trust,
    project_root,
    read_settings,
)


# 快捷键动作名到默认按键序列。名称稳定，供设置文件覆盖。
DEFAULT_KEYBINDINGS: dict[str, tuple[str, ...]] = {
    "toggleTool": ("c-o",),
    "historyView": ("f7",),
    "reviewDiff": ("f4",),
    "scrollUp": ("pageup",),
    "scrollDown": ("pagedown",),
    "submit": ("c-m",),
    "complete": ("tab",),
    "dismiss": ("escape",),
    "newline": ("c-j",),
    "interrupt": ("c-c",),
    "externalEditor": ("c-x", "c-e"),
}
KNOWN_ACTIONS = frozenset(DEFAULT_KEYBINDINGS)


@dataclass(frozen=True)
class Theme:
    """终端配色。默认值即历史硬编码样式，保证默认主题不变。"""

    name: str = "default"
    user_style: str = "bold"
    reasoning_style: str = "dim italic"
    code_theme: str = "monokai"
    tool_style: str = "white on #253342"
    tool_style_ok: str = "white on #20392d"
    tool_style_error: str = "white on #482c31"


DEFAULT_THEME = Theme()

# 具名预设；用户可用 ``ui.theme`` 选择，或在其上覆盖单项样式。
THEME_PRESETS: dict[str, Theme] = {
    "default": DEFAULT_THEME,
    "light": Theme(
        name="light",
        user_style="bold #1a1a1a",
        reasoning_style="italic #555555",
        code_theme="default",
        tool_style="black on #e8e8e8",
        tool_style_ok="black on #dcefdc",
        tool_style_error="black on #f4dcdc",
    ),
    "mono": Theme(
        name="mono",
        user_style="bold",
        reasoning_style="dim italic",
        code_theme="default",
        tool_style="",
        tool_style_ok="",
        tool_style_error="",
    ),
}

# 主题对象允许覆盖的字段（JSON 键 -> Theme 字段）。
_THEME_FIELDS = {
    "userStyle": "user_style",
    "reasoningStyle": "reasoning_style",
    "codeTheme": "code_theme",
    "toolStyle": "tool_style",
    "toolStyleOk": "tool_style_ok",
    "toolStyleError": "tool_style_error",
}


@dataclass(frozen=True)
class DisplaySettings:
    """终端展示选项。默认与历史行为一致。"""

    tool_preview_lines: int = 12
    show_reasoning: bool = True


DEFAULT_DISPLAY = DisplaySettings()


@dataclass(frozen=True)
class UiSettings:
    theme: Theme = DEFAULT_THEME
    keybindings: tuple[tuple[str, tuple[str, ...]], ...] = ()
    display: DisplaySettings = DEFAULT_DISPLAY
    diagnostics: tuple[str, ...] = ()
    # 仅在设置文件无法读取/解析时为 True；此时调用方应保留上一份可用配置。
    load_failed: bool = False

    def overrides(self) -> dict[str, tuple[str, ...]]:
        return dict(self.keybindings)

    def binding(self, action: str) -> tuple[str, ...]:
        for name, keys in self.keybindings:
            if name == action:
                return keys
        return DEFAULT_KEYBINDINGS[action]

    def fingerprint(self) -> str:
        """内容指纹；相同设置得到相同指纹，用于重载去重。"""
        material = json.dumps(
            {
                "theme": asdict(self.theme),
                "display": asdict(self.display),
                "keybindings": sorted((name, list(keys)) for name, keys in self.keybindings),
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        return sha256(material.encode("utf-8")).hexdigest()


DEFAULT_UI = UiSettings()


def _string(value) -> bool:
    return isinstance(value, str)


def _theme(value, path: str, diagnostics: list[str]) -> Theme:
    if _string(value):
        if value in THEME_PRESETS:
            return THEME_PRESETS[value]
        diagnostics.append(f"{path}：未知主题 {value!r}，使用默认主题。")
        return DEFAULT_THEME
    if not isinstance(value, dict):
        diagnostics.append(f"{path}：ui.theme 必须是预设名称或对象，使用默认主题。")
        return DEFAULT_THEME
    preset = value.get("preset", "default")
    if not _string(preset) or preset not in THEME_PRESETS:
        diagnostics.append(f"{path}：未知主题预设 {preset!r}，使用默认主题。")
        base = DEFAULT_THEME
    else:
        base = THEME_PRESETS[preset]
    fields = {}
    for key, item in value.items():
        if key == "preset":
            continue
        field = _THEME_FIELDS.get(key)
        if field is None:
            diagnostics.append(f"{path}：ui.theme 不支持字段 {key!r}，已忽略。")
            continue
        if not _string(item):
            diagnostics.append(f"{path}：ui.theme.{key} 必须是字符串，已忽略。")
            continue
        fields[field] = item
    return replace(base, **fields)


def _keybindings(value, path: str, diagnostics: list[str]) -> tuple[tuple[str, tuple[str, ...]], ...]:
    if value is None:
        return ()
    if not isinstance(value, dict):
        diagnostics.append(f"{path}：ui.keybindings 必须是对象，已忽略。")
        return ()
    result: dict[str, tuple[str, ...]] = {}
    for action, keys in value.items():
        if action not in KNOWN_ACTIONS:
            diagnostics.append(f"{path}：未知快捷键动作 {action!r}，已忽略。")
            continue
        if _string(keys):
            specs = (keys,)
        elif isinstance(keys, list) and keys and all(_string(k) and k.strip() for k in keys):
            specs = tuple(keys)
        else:
            diagnostics.append(f"{path}：ui.keybindings.{action} 必须是按键字符串或非空字符串数组，已忽略。")
            continue
        result[action] = specs
    return tuple(sorted(result.items()))


def _display(value, path: str, diagnostics: list[str]) -> DisplaySettings:
    if value is None:
        return DEFAULT_DISPLAY
    if not isinstance(value, dict):
        diagnostics.append(f"{path}：ui.display 必须是对象，已忽略。")
        return DEFAULT_DISPLAY
    settings = {}
    for key, item in value.items():
        if key == "toolPreviewLines":
            if type(item) is int and item >= 1:
                settings["tool_preview_lines"] = item
            else:
                diagnostics.append(f"{path}：ui.display.toolPreviewLines 必须是大于等于 1 的整数，已忽略。")
        elif key == "showReasoning":
            if type(item) is bool:
                settings["show_reasoning"] = item
            else:
                diagnostics.append(f"{path}：ui.display.showReasoning 必须是布尔值，已忽略。")
        else:
            diagnostics.append(f"{path}：ui.display 不支持字段 {key!r}，已忽略。")
    return replace(DEFAULT_DISPLAY, **settings)


def _merge_ui(user: dict, project: dict) -> dict:
    """项目 ui 覆盖用户 ui；仅合并已知子键，未知键交由字段校验处理。"""
    merged = {}
    for source in (user, project):
        ui = source.get("ui") if isinstance(source, dict) else None
        if isinstance(ui, dict):
            merged.update(ui)
    return merged


def resolve_ui_settings(config: Config, workspace: str | None = None) -> UiSettings:
    """读取并校验 UI 设置；任何错误都回退默认并记入诊断，绝不抛出。

    设置文件本身无法读取或解析时置 ``load_failed``，调用方据此保留上一份可用
    配置（重载场景）；字段级校验错误只回退对应字段，仍返回可用配置。
    ``workspace`` 指定生效工作区（会话绑定工作区优先），缺省用 ``config.workspace``。
    """
    diagnostics: list[str] = []
    home = Path.home()
    try:
        workspace = Path(workspace or config.workspace).resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        diagnostics.append(f"工作区解析失败，使用默认主题与快捷键：{exc}")
        return UiSettings(diagnostics=tuple(diagnostics))
    try:
        root = project_root(workspace)
    except (OSError, RuntimeError):
        root = workspace
    user_path = home / ".coding-agent/settings.json"
    try:
        user_settings = read_settings(user_path)
    except (OSError, ValueError, RuntimeError) as exc:
        diagnostics.append(f"UI 设置读取失败，使用默认主题与快捷键：{exc}")
        return UiSettings(diagnostics=tuple(diagnostics), load_failed=True)

    try:
        trusted = project_resource_trust(root, user_settings, config.trust_project_resources)
    except (OSError, ValueError, RuntimeError) as exc:
        diagnostics.append(f"项目资源信任读取失败，按未信任处理：{exc}")
        trusted = False
    project_settings: dict = {}
    if trusted:
        try:
            project_settings = read_settings(workspace / ".coding-agent/settings.json")
        except (OSError, ValueError, RuntimeError) as exc:
            diagnostics.append(f"项目 UI 设置读取失败，使用用户设置：{exc}")
            project_settings = {}

    merged = _merge_ui(user_settings, project_settings)
    theme = _theme(merged.get("theme", "default"), str(user_path), diagnostics)
    keybindings = _keybindings(merged.get("keybindings"), str(user_path), diagnostics)
    display = _display(merged.get("display"), str(user_path), diagnostics)
    return UiSettings(theme=theme, keybindings=keybindings, display=display,
                      diagnostics=tuple(diagnostics))
