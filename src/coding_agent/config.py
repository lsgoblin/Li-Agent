"""编程 Agent 应用配置。

约定：所有可调参数集中在这里，其它模块不直接读环境变量。
"""

from __future__ import annotations

import json
import re
from hashlib import sha256
from urllib.parse import urlsplit
import os
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path

from agent_ai.types import REASONING_EFFORTS
from .profile import HarnessProfile, read_profile, requested_profile


def startup_profile(user_settings=None):
    name = requested_profile.get()
    if name is None:
        if user_settings is None:
            user_settings = read_settings(Path.home() / ".coding-agent/settings.json")
        name = user_settings.get("harnessProfile")
    return read_profile(name)


BUDGET_FIELDS = ("context_token_budget", "max_output_tokens", "context_safety_margin")
DEFAULT_OUTPUT_RESERVE = 32_000


def _dotenv_entries(path: str | Path):
    p = Path(path)
    if not p.is_file():
        return
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        yield key, value


def _env_name(name: str) -> str:
    return name.upper() if os.name == "nt" else name


def load_dotenv(path: str | Path = ".env") -> None:
    """把 .env 读进环境变量，已存在的变量不覆盖。"""
    StartupEnv(path).load()


class StartupEnv:
    """在同一启动流程内保留 .env 注入的来源，优先使用当前进程值。"""

    def __init__(self, path: str | Path = ".env") -> None:
        self.path = Path(path).absolute()
        self._entries = tuple((_env_name(key), value) for key, value in _dotenv_entries(self.path))
        self._applied: dict[str, str] = {}

    def load(self) -> None:
        for key, value in self._entries:
            if key not in os.environ:
                os.environ.setdefault(key, value)
                self._applied[key] = value
            elif os.environ[key] != self._applied.get(key):
                self._applied.pop(key, None)

    def api_key_status(self) -> tuple[str, str]:
        """按启动优先级检查本地配置，不向进程写入 .env。"""
        name = "AGENT_API_KEY"
        value = os.environ.get(name)
        source = "process_env"
        if value is None:
            value = next((value for key, value in self._entries if key == name), None)
            if value is None:
                return "none", "missing"
            source = "dotenv"
        elif self._applied.get(name) == value:
            source = "dotenv"
        return source, "configured" if value.strip() else "blank"

    def source(self, key: str) -> str:
        origin = self.path if key in self._applied else "进程环境"
        return f"{origin} [{key}]"


def project_root(workspace: Path) -> Path:
    return next((p for p in (workspace, *workspace.parents) if (p / ".git").exists()), workspace)


def read_settings(path: Path, *, parse_float=float) -> dict:
    try:
        with path.open("rb") as stream:
            data = stream.read(65537)
    except FileNotFoundError:
        return {}
    except OSError:
        raise ValueError(f"{path}：无法读取设置文件。") from None
    if len(data) > 65536:
        raise ValueError(f"{path}：设置文件超过 64 KiB。")
    try:
        value = json.loads(data.decode("utf-8-sig"), parse_float=parse_float)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}：JSON 格式错误（第 {exc.lineno} 行，第 {exc.colno} 列）。") from None
    except (ValueError, RecursionError):
        raise ValueError(f"{path}：设置必须是有效的 UTF-8 JSON。") from None
    if not isinstance(value, dict):
        raise ValueError(f"{path}：设置顶层必须是 JSON 对象。")
    return value


def credential_env_names(*, strict: bool = True) -> set[str]:
    """工具启动时严格检查。离线导出尽量保留所有可识别的脱敏项。"""
    names = {"AGENT_API_KEY", "AGENT_RPC_TOKEN", "LI_AGENT_TAVILY_SEARCH_KEY", "LI_AGENT_DEEPSEEK_SEARCH_KEY"}
    try:
        providers = read_settings(Path.home() / ".coding-agent/settings.json").get("providers", {})
    except ValueError:
        if strict:
            raise
        return names
    if not isinstance(providers, dict):
        if strict:
            raise ValueError("providers 必须是对象。")
        return names
    for item in providers.values():
        ref = item.get("apiKeyEnv") if isinstance(item, dict) else None
        if isinstance(ref, str) and re.fullmatch("[A-Za-z_][A-Za-z_0-9]*", ref):
            names.add(_env_name(ref))
        elif strict:
            raise ValueError("服务商的 apiKeyEnv 必须是环境变量名。")
    return names


PROJECT_RESOURCE_TRUST = "trustedProjectResources"


def _project_decisions(settings: dict, key: str) -> dict[str, bool]:
    decisions = settings.get(key, {})
    if not isinstance(decisions, dict) or any(
        not isinstance(path, str) or not Path(path).is_absolute() or type(allowed) is not bool
        for path, allowed in decisions.items()
    ):
        raise ValueError(f"用户设置 [{key}] 必须是绝对项目根到布尔值的映射。")
    return decisions


def project_resource_decisions(settings: dict) -> dict[str, bool]:
    return _project_decisions(settings, PROJECT_RESOURCE_TRUST)


def project_resource_trust(root: Path, settings: dict, override: bool | None) -> bool | None:
    if override is not None and type(override) is not bool:
        raise ValueError("trust_project_resources 必须是布尔值或 None。")
    decisions = project_resource_decisions(settings)
    if override is not None:
        return override
    applicable = {allowed for path, allowed in decisions.items() if Path(path).resolve() == root}
    return False not in applicable if applicable else None


PROJECT_EXTENSION_TRUST = "trustedProjectExtensions"


def project_extension_decisions(settings: dict) -> dict[str, bool]:
    return _project_decisions(settings, PROJECT_EXTENSION_TRUST)


def project_extension_trust(root: Path, settings: dict, override: bool | None) -> bool:
    """项目扩展默认不运行；只有单次或持久显式授权才返回 True。"""
    if override is not None and type(override) is not bool:
        raise ValueError("trust_project_extensions 必须是布尔值或 None。")
    if override is not None:
        return override
    decisions = project_extension_decisions(settings)
    applicable = {allowed for path, allowed in decisions.items() if Path(path).resolve() == root}
    return False not in applicable if applicable else False


_RUNTIME_FIELDS = {
    "useSummary": "use_summary",
    "contextSafetyMargin": "context_safety_margin",
    "contextTokenBudget": "context_token_budget",
    "maxOutputTokens": "max_output_tokens",
    "modelMaxRetries": "model_max_retries",
    "discoveryTools": "discovery_tools",
}


def _project_runtime_settings(path: Path, workspace: Path, root: Path) -> dict:
    target = path.resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"{path}：项目设置路径超出工作区。")
    settings = read_settings(path)
    if not target.is_relative_to(workspace) and "runtime" in settings:
        raise ValueError(f"{path} [runtime]：项目设置路径超出工作区。")
    return settings


def _runtime_settings(path: Path, settings: dict) -> dict:
    runtime = settings.get("runtime", {})
    if not isinstance(runtime, dict):
        raise ValueError(f"{path} [runtime] 必须是 JSON 对象。")
    # 兼容旧设置文件，步数上限只接受本次调用提供的值。
    runtime = {key: value for key, value in runtime.items() if key != "maxSteps"}
    for key in runtime:
        if key not in _RUNTIME_FIELDS:
            # JSON 属性名也来自不可信文件，只显示形如配置键的名称。
            secret = os.environ.get("AGENT_API_KEY", "").strip()
            name = "runtime"
            if key.isascii() and key.isidentifier() and len(key) <= 64 and not (secret and secret in key):
                name = f"runtime.{key}"
            raise ValueError(f"{path} [{name}] 不支持此设置。")
    return runtime


def _boolean(value: str) -> bool:
    value = value.lower()
    if value not in ("true", "false"):
        raise ValueError
    return value == "true"


def _paths(value: str) -> tuple:
    paths = json.loads(value)
    if not isinstance(paths, list):
        raise ValueError
    return tuple(paths)


class MissingConnectionError(RuntimeError):
    """保留安全的缺项名称，供离线诊断使用。"""

    def __init__(self, fields: list[str], details: str):
        self.fields = tuple(fields)
        super().__init__(f"缺少 {', '.join(fields)}。{details}请在 .env、环境变量或用户设置中填写。")


class _ConfigError(ValueError):
    def __init__(self, message: str, *fields: str):
        super().__init__(message)
        self.fields = fields


@dataclass(frozen=True)
class ModelProfile:
    image_input: bool = False
    reasoning_effort: str | None = None
    reasoning_efforts: tuple[str, ...] | None = None


@dataclass(frozen=True)
class SubagentProfile:
    """会话只保存绑定摘要。提示词和调用上限始终从当前角色定义解析。"""
    binding: dict
    prompt: str | None = field(repr=False)
    max_model_requests: int | None = None
    max_tool_calls: int | None = None


def _model_profiles(path: Path, settings: dict) -> dict[str, ModelProfile]:
    raw = settings.get("models", {})
    if not isinstance(raw, dict):
        raise ValueError(f"{path} [models] 必须是模型名称到设置对象的映射。")
    profiles = {}
    for index, (model, options) in enumerate(raw.items(), 1):
        source = f"{path} [models 第 {index} 项]"
        if not model or any(c.isspace() or not c.isprintable() for c in model):
            raise ValueError(f"{source} 模型名称必须非空且不含空白或控制字符。")
        if not isinstance(options, dict) or options.keys() - {"imageInput", "reasoningEffort", "reasoningEfforts", "pricing"}:
            raise ValueError(f"{source} 只支持 imageInput、reasoningEffort、reasoningEfforts 和 pricing。")
        image_input = options.get("imageInput", False)
        if type(image_input) is not bool:
            raise ValueError(f"{source} [imageInput] 必须是布尔值。")
        effort = options.get("reasoningEffort")
        if effort is not None and effort not in REASONING_EFFORTS:
            raise ValueError(f"{source} [reasoningEffort] 必须是 {'、'.join(REASONING_EFFORTS)} 或 null。")
        levels = options.get("reasoningEfforts")
        if levels is not None:
            if (not isinstance(levels, list) or any(x not in REASONING_EFFORTS for x in levels)
                    or effort is not None and effort not in levels):
                raise ValueError(f"{source} reasoningEfforts 档位列表无效或与 reasoningEffort 冲突。")
            levels = tuple(dict.fromkeys(levels))
        profiles[model] = ModelProfile(image_input, effort, levels)
    return profiles


PRICE_BUCKETS = ("input", "output", "cacheRead", "cacheWrite")


@dataclass(frozen=True)
class Provider:
    protocol: str
    url: str
    key: str = field(repr=False)
    models: dict[str, ModelProfile]
    unavailable: str = ""


def valid_provider_url(url):
    try:
        parts = urlsplit(url)
        valid = (parts.hostname and parts.username is None and not parts.query and not parts.fragment
                 and (parts.scheme == "https" or parts.scheme == "http" and parts.hostname in
                      {"localhost", "127.0.0.1", "::1"}) and url.isprintable() and not re.search(r"[\\\s?#]", url))
        _ = parts.port
    except ValueError:
        valid = False
    return bool(valid)


def _providers(path, settings):
    raw = settings.get("providers", {})
    if not isinstance(raw, dict):
        raise ValueError("providers 必须是对象。")
    result = {}
    legacy_key = os.getenv("AGENT_API_KEY", "").strip()
    owners = {}
    for name, item in raw.items():
        if (not re.fullmatch(r"[A-Za-z0-9_-]+", name) or not isinstance(item, dict)
                or set(item) != {"protocol", "baseUrl", "apiKeyEnv", "models"}
                or not all(isinstance(item[k], str) for k in ("protocol", "baseUrl", "apiKeyEnv"))):
            raise ValueError("服务商必须配置 protocol、baseUrl、apiKeyEnv、models。")
        protocol, url, ref = item["protocol"], item["baseUrl"].rstrip("/"), item["apiKeyEnv"]
        if protocol not in ("openai", "responses", "anthropic", "gemini"):
            raise ValueError("服务商协议不支持。")
        if not valid_provider_url(url):
            raise ValueError("服务商 baseUrl 必须是无认证、查询或片段的 HTTPS 地址，回环可用 HTTP。")
        if not re.fullmatch("[A-Za-z_][A-Za-z_0-9]*", ref):
            raise ValueError(f"服务商 {name} 的 apiKeyEnv 必须是环境变量名。")
        key = os.getenv(ref, "").strip()
        problem = ""
        if not key or key.startswith("REPLACE_WITH_"):
            problem = f"请设置独立凭据 {ref} 后重启 Li-Agent"
        elif not key.isascii() or not key.isprintable():
            problem = f"独立凭据 {ref} 格式无效"
        elif key == legacy_key or key in owners:
            problem = "请使用独立凭据，当前密钥与其他端点重复"
            if key in owners:
                other = owners[key]
                result[other] = replace(result[other], key="", unavailable=problem)
        else:
            owners[key] = name
        models = _model_profiles(path, item)
        if not models or any(k in (".", "..") or len(k)+len(name)>254 for k in models):
            raise ValueError("服务商模型列表为空或名称无效。")
        if protocol not in ("openai", "responses") and any(
                m.reasoning_effort or m.reasoning_efforts for m in models.values()):
            raise ValueError("原生协议暂不支持 reasoningEffort。")
        result[name] = Provider(protocol, url, "" if problem else key, models, problem)
    return result


@dataclass(frozen=True)
class ModelPricing:
    currency: str
    per_tokens: int
    rates: dict[str, Decimal]


def load_model_prices() -> dict[str, ModelPricing]:
    """只为离线用量报告读取单价，不要求加载模型连接配置。"""
    path = Path.home() / ".coding-agent/settings.json"
    settings = read_settings(path, parse_float=Decimal)
    profiles = _model_profiles(path, settings)
    prices = {}
    for index, model in enumerate(profiles, 1):
        raw = settings["models"][model].get("pricing")
        if raw is None:
            continue
        source = f"{path} [models 第 {index} 项 pricing]"
        if not isinstance(raw, dict) or raw.keys() - {"currency", "perTokens", *PRICE_BUCKETS}:
            raise ValueError(f"{source} 须为含 currency、perTokens 与单价项的对象。")
        currency = raw.get("currency")
        if (not isinstance(currency, str) or len(currency) != 3
                or not currency.isascii() or not currency.isalpha() or not currency.isupper()):
            raise ValueError(f"{source} [currency] 须为三个大写 ASCII 字母。")
        unit = raw.get("perTokens")
        if type(unit) is not int or unit < 1:
            raise ValueError(f"{source} [perTokens] 须为正整数。")
        rates = {}
        for key in PRICE_BUCKETS:
            value = raw.get(key)
            if value is None:
                continue
            try:
                rate = Decimal(value) if type(value) in (Decimal, int, str) else Decimal(-1)
                if not rate.is_finite() or rate < 0:
                    raise InvalidOperation
            except InvalidOperation:
                raise ValueError(f"{source} [{key}] 须为有限非负十进制数。") from None
            rates[key] = rate
        prices[model] = ModelPricing(currency, unit, rates)
    return prices


PERMISSIONS = ("read-only", "workspace-write", "default", "full-access")
APPROVAL_POLICIES = ("ask", "never")


@dataclass(frozen=True, kw_only=True)
class PermissionOptions:
    permissions: str = "default"
    approval_policy: str = "ask"

    def __post_init__(self):
        if self.permissions not in PERMISSIONS or self.approval_policy not in APPROVAL_POLICIES:
            raise ValueError("权限或审批策略无效，请检查 --permissions 和 --approval-policy。")


@dataclass(frozen=True)
class ApprovalConfig(PermissionOptions):
    """离线查看或取消审批所需的启动配置。"""

    api_key: str = field(repr=False)
    session_dir: str
    bash_path: str | None
    bash_options: object | None = None


@dataclass(frozen=True)
class Config(PermissionOptions):
    permission_limit: str = field(default="full-access", kw_only=True)
    harness: HarnessProfile = field(default_factory=HarnessProfile, kw_only=True, repr=False)

    @property
    def effective_permissions(self):
        if self.read_only or self.plan_mode:
            return "read-only"
        return min(self.permissions, self.permission_limit, key=PERMISSIONS.index)

    def permission_summary(self, scoped=False):
        limits = [f"宿主上限 {self.permission_limit}"]
        if self.plan_mode:
            limits.append("Plan")
        if self.read_only:
            limits.append(self.preset or "宿主只读")
        if self.allowed_tools is not None:
            limits.append("工具白名单")
        mode = self.effective_permissions
        if scoped:
            limits.append("用户限定项目")
            if mode != "read-only":
                mode = "workspace-write"
        return f"权限 {mode} · 审批 {self.approval_policy} · " + " · ".join(limits)

    api_key: str = field(repr=False)
    base_url: str
    model: str
    max_steps: int | None = None
    max_model_requests: int | None = field(default=None, kw_only=True)
    max_tool_calls: int | None = field(default=None, kw_only=True)
    max_active_seconds: int | None = field(default=None, kw_only=True)
    max_parallel_calls: int | None = field(default=None, kw_only=True)
    security_audit: bool = field(default=False, kw_only=True)
    no_progress_limit: int = 3
    # 文件工具的工作区根目录，也是 Bash 的初始目录。
    workspace: str = "."
    session_dir: str = ".agent-sessions"

    context_token_budget: int = 40_000
    max_output_tokens: int | None = None
    context_safety_margin: int = 4_000
    use_summary: bool = True
    convergence_hints: bool = field(default=False, kw_only=True)
    bash_options: object | None = field(default=None, repr=False, compare=False)
    bash_path: str | None = None
    bash_fallback_encoding: str | None = None
    discovery_tools: bool = False
    fallback_models: tuple[str, ...] = ()
    model_max_retries: int = 2
    skill_paths: tuple[str, ...] = ()
    no_skills: bool | None = None
    enable_skill_commands: bool | None = None
    trust_project_skills: bool | None = None
    trust_project_resources: bool | None = None
    trust_project_extensions: bool | None = None
    plan_mode: bool = field(default=False, kw_only=True)
    _host_plan_mode: bool | None = field(default=None, kw_only=True, repr=False)
    preset: str | None = field(default=None, kw_only=True)
    preset_role: str | None = field(default=None, kw_only=True)
    required_plugins: tuple[str, ...] = field(default=(), kw_only=True)
    preset_digest: str | None = field(default=None, kw_only=True)
    preset_plugins: tuple[str, ...] | None = field(default=None, kw_only=True)
    enabled_plugins: tuple[str, ...] | None = field(default=None, kw_only=True)
    disabled_plugins: tuple[str, ...] = field(default=(), kw_only=True)
    read_only: bool = field(default=False, kw_only=True)
    allowed_tools: tuple[str, ...] | None = field(default=None, kw_only=True)
    preset_plugin_config: dict[str, dict] = field(default_factory=dict, kw_only=True, repr=False)
    plugin_config: dict[str, dict] = field(default_factory=dict, kw_only=True, repr=False)
    _delegated_from: str | None = field(default=None, repr=False, kw_only=True)
    _delegated_tools: tuple[str, ...] | None = field(default=None, repr=False, kw_only=True)
    auto_delegate: bool = field(default=True, kw_only=True)
    subagent_models: tuple[str, ...] | None = field(default=None, kw_only=True)
    disabled_subagent_roles: tuple[str, ...] = field(default=(), kw_only=True)
    child_profile: SubagentProfile | None = field(default=None, kw_only=True, repr=False)
    isolate_plugins: bool = field(default=False, kw_only=True)
    plugin_grants: dict[str, tuple[str, ...]] = field(default_factory=dict, kw_only=True, repr=False)
    providers: dict[str, Provider] = field(default_factory=dict, repr=False)
    image_models: tuple[str, ...] = ()
    model_profiles: dict[str, ModelProfile] = field(default_factory=dict, repr=False)
    # from_env 记录项目覆盖前的用户值和宿主覆盖项，供 SDK 切换会话工作区。
    _runtime_base: dict | None = field(default=None, repr=False, compare=False, kw_only=True)
    # replace 会复制这些来源信息，即使调用方已经改写 workspace。
    _bound_workspace: Path | None = field(default=None, repr=False, compare=False, kw_only=True)
    _workspace_identity: tuple[int, int] | None = field(default=None, repr=False, compare=False, kw_only=True)
    _bound_root: Path | None = field(default=None, repr=False, compare=False, kw_only=True)
    _resolved_runtime: dict | None = field(default=None, repr=False, compare=False, kw_only=True)
    _chat_budget: bool = field(default=False, kw_only=True, repr=False)
    _budget_origins: dict[str, tuple[int | None, str]] = field(
        default_factory=dict, repr=False, compare=False, kw_only=True,
    )

    @property
    def host_plan_mode(self) -> bool:
        return self.plan_mode if self._host_plan_mode is None else self._host_plan_mode

    def with_session_plan(self, enabled: bool) -> Config:
        # 首次绑定时保留宿主下限。分叉、打开和用户切换只替换会话部分。
        return replace(self, plan_mode=self.host_plan_mode or enabled, _host_plan_mode=self.host_plan_mode)

    def execution_stopped(self, *, delegation_parent: str | None = None) -> bool:
        """A parent-specific marker revokes all its children without stopping unrelated work."""
        names = ["STOP"]
        parent = self._delegated_from or delegation_parent
        if parent:
            names.append("STOP-" + parent)
        for name in names:
            try:
                (Path.home() / ".coding-agent" / name).lstat()
            except FileNotFoundError:
                continue
            except (OSError, RuntimeError):
                return True
            return True
        return False

    def check_workspace_binding(self) -> None:
        path = Path(self.workspace).resolve()
        info = path.stat()
        if (path != self._bound_workspace or project_root(path) != self._bound_root
                or (info.st_dev, info.st_ino) != self._workspace_identity):
            raise ValueError("工作区或项目根已变化，请重新构建 Agent。")

    def plugin_settings(self):
        """按覆盖顺序提供配置层。项目设置不能自行授予资源信任。"""
        user_path = Path.home() / ".coding-agent/settings.json"
        user = read_settings(user_path)
        yield str(user_path), user.get("plugin_config", {})
        if project_resource_trust(self._bound_root, user, self.trust_project_resources):
            path = self._bound_workspace / ".coding-agent/settings.json"
            if path.resolve() != path:
                raise ValueError(f"{path}：插件配置不允许路径重定向")
            yield str(path), read_settings(path).get("plugin_config", {})
        yield "preset_plugin_config", self.preset_plugin_config
        yield "plugin_config", self.plugin_config

    def for_workspace(self, path: Path) -> Config:
        path = path.resolve()
        root = project_root(path)
        if self._bound_workspace == path and self._bound_root == root:
            return replace(self, workspace=str(path))
        if root != self._bound_root:
            # 保留宿主显式禁止，只撤掉上一个项目的许可。
            self = replace(self, plugin_grants={}, plugin_config={}, preset_plugin_config={}, **{
                name: None for name in ("trust_project_extensions", "trust_project_resources", "trust_project_skills")
                if getattr(self, name) is True
            })
        if self._runtime_base is None:
            return replace(self, workspace=str(path), _bound_workspace=path, _bound_root=root, _workspace_identity=None)
        # 宿主用 replace 修改过的值退出后续项目覆盖，跨多次切换仍生效。
        base = {name: item for name, item in self._runtime_base.items()
                if getattr(self, name) == self._resolved_runtime[name]}
        values = dict(base)
        user = read_settings(Path.home() / ".coding-agent/settings.json")
        origins = dict(self._budget_origins)
        if project_resource_trust(root, user, self.trust_project_resources):
            target = path / ".coding-agent/settings.json"
            settings = _project_runtime_settings(target, path, root)
            for key, value in _runtime_settings(target, settings).items():
                name = _RUNTIME_FIELDS[key]
                if name in values:
                    if value is None and key == "maxOutputTokens":
                        raise ValueError(f"{target} [runtime.maxOutputTokens] 必须是正整数。")
                    values[name] = (value, f"{target} [runtime.{key}]")
        for name in values.keys() & origins.keys():
            origins[name] = values[name]
        return replace(self, workspace=str(path), _bound_workspace=path, _bound_root=root, _workspace_identity=None, _budget_origins=origins,
                       _runtime_base=base, _resolved_runtime=None,
                       **{key: value for key, (value, _) in values.items()})

    def __post_init__(self) -> None:
        super().__post_init__()
        if not isinstance(self.harness, HarnessProfile):
            raise ValueError("无效的启动组合")
        if self.preset is None and self.harness.preset is not None:
            object.__setattr__(self, "preset", self.harness.preset)
        if self.providers:
            if self.model not in self.model_catalog:
                raise ValueError("服务商或模型未配置。")
            provider = self.providers[self.provider_id]
            self.require_credentials(self.model)
            object.__setattr__(self, "base_url", provider.url)
            object.__setattr__(self, "api_key", provider.key)
            object.__setattr__(self, "model_profiles", {
                f"@{name}/{model}" if name else model: profile
                for name, entry in self.providers.items() for model, profile in entry.models.items()
            })
            object.__setattr__(self, "image_models", tuple(k for k,v in self.model_profiles.items() if v.image_input))
        if self.permission_limit not in PERMISSIONS:
            raise ValueError("宿主权限上限无效")
        if type(self.isolate_plugins) is not bool:
            raise ValueError("isolate_plugins 必须是布尔值")
        if type(self.auto_delegate) is not bool:
            raise ValueError("autoDelegate 必须是布尔值")
        for names in (self.subagent_models if self.subagent_models is not None else (), self.disabled_subagent_roles):
            if not isinstance(names, tuple) or not all(
                    isinstance(n, str) and n and n.isprintable() and not any(c.isspace() for c in n) for n in names):
                raise ValueError("子 Agent 名称列表无效")
        if type(self.plan_mode) is not bool or type(self.read_only) is not bool or not isinstance(self.plugin_grants, dict):
            raise ValueError("无效的只读或插件授权配置")
        for name in ("preset_plugin_config", "plugin_config"):
            layer = getattr(self, name)
            if not isinstance(layer, dict) or any(not isinstance(k, str) or not isinstance(v, dict)
                                                  for k, v in layer.items()):
                raise ValueError(f"{name} 必须是插件 ID 到配置对象的映射")
        for names in (self.preset_plugins, self.enabled_plugins, self.disabled_plugins, self.allowed_tools, *self.plugin_grants.values()):
            if names is not None and (not isinstance(names, tuple) or not all(isinstance(n, str) for n in names)):
                raise ValueError("工具和权限列表必须为字符串元组")
        if self._bound_workspace is None:
            object.__setattr__(self, "_bound_workspace", Path(self.workspace).resolve())
        if self._workspace_identity is None and self._bound_workspace.is_dir():
            info = self._bound_workspace.stat()
            object.__setattr__(self, "_workspace_identity", (info.st_dev, info.st_ino))
        if self._bound_root is None:
            object.__setattr__(self, "_bound_root", project_root(self._bound_workspace))
        if self._runtime_base is not None and self._resolved_runtime is None:
            object.__setattr__(self, "_resolved_runtime", {k: getattr(self, k) for k in self._runtime_base})
        if (not isinstance(self.skill_paths, tuple)
                or any(not isinstance(p, str) or not p.strip() for p in self.skill_paths)):
            raise _ConfigError("skill_paths 必须是非空路径字符串的元组。", "skill_paths")
        for name in ("no_skills", "enable_skill_commands", "trust_project_skills",
                     "trust_project_resources", "trust_project_extensions"):
            if getattr(self, name) is not None and type(getattr(self, name)) is not bool:
                raise _ConfigError(f"{name} 必须是布尔值或 None。", name)
        for name in ("base_url", "model"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise _ConfigError(f"{name} 必须是非空字符串。", name)
        for name in ("fallback_models", "image_models"):
            models = getattr(self, name)
            if not isinstance(models, tuple) or any(
                not isinstance(m, str) or not m.strip() or any(c.isspace() for c in m)
                for m in models
            ):
                raise _ConfigError(f"{name} 必须是非空模型名称的元组。", name)
        if not isinstance(self.session_dir, str) or not self.session_dir.strip():
            raise _ConfigError("session_dir 必须是非空路径。", "session_dir")
        for name in ("convergence_hints", "use_summary", "discovery_tools"):
            if type(getattr(self, name)) is not bool:
                raise _ConfigError(f"{name} 必须是布尔值。", name)
        if self.bash_fallback_encoding is not None:
            try:
                b"\x00".decode(self.bash_fallback_encoding, errors="replace")
            except LookupError:
                raise _ConfigError("AGENT_BASH_FALLBACK_ENCODING 必须是有效的文本编码。",
                                   "bash_fallback_encoding") from None
        if type(self.model_max_retries) is not int or not 0 <= self.model_max_retries <= 10:
            raise _ConfigError("model_max_retries 必须在 0～10 之间。", "model_max_retries")
        for name in ("max_model_requests", "max_tool_calls", "max_active_seconds", "max_parallel_calls"):
            limit = getattr(self, name)
            if limit is not None and (type(limit) is not int or limit < 1):
                raise _ConfigError(f"{name} 必须是正整数。", name)
        if type(self.security_audit) is not bool:
            raise _ConfigError("securityAudit 必须是布尔值。", "security_audit")
        if self.max_steps is not None and (type(self.max_steps) is not int or self.max_steps < 1):
            raise _ConfigError("max_steps 必须是大于等于 1 的整数。", "max_steps")
        fields = ("no_progress_limit", "context_token_budget", "context_safety_margin")
        if self.max_output_tokens is not None:
            fields += ("max_output_tokens",)
        for name in fields:
            value = getattr(self, name)
            minimum = 0 if name == "context_safety_margin" else 1
            if type(value) is not int or value < minimum:
                raise _ConfigError(f"{name} 必须是大于等于 {minimum} 的整数。", name)

        if self.input_token_budget < 1:
            budget_field = "output_token_reserve" if self.max_output_tokens is None else "max_output_tokens"
            budget_label = "输出预留" if budget_field == "output_token_reserve" else "输出上限"
            raise _ConfigError(
                f"context_token_budget 必须大于{budget_label}与安全余量之和。",
                "context_token_budget", budget_field, "context_safety_margin",
            )

    @property
    def output_token_reserve(self) -> int | None:
        if self.max_output_tokens is not None:
            return None
        if self._chat_budget:
            return DEFAULT_OUTPUT_RESERVE
        # 小预算沿用原有输入空间，大窗口最多预留 32k。预留不传给端点。
        available = self.context_token_budget - self.context_safety_margin
        return min(DEFAULT_OUTPUT_RESERVE, max(4_000, available - 32_000))

    @property
    def input_token_budget(self) -> int:
        reserve = self.output_token_reserve or self.max_output_tokens or 0
        return self.context_token_budget - reserve - self.context_safety_margin

    @property
    def budget_sources(self) -> dict[str, str]:
        result = {}
        fields = BUDGET_FIELDS
        if self.output_token_reserve is not None:
            fields += ("output_token_reserve",)
        for name in fields:
            if name == "output_token_reserve":
                result[name] = "会话默认输出预留" if self._chat_budget else "本地输出预留"
                continue
            if name == "max_output_tokens" and self.max_output_tokens is None:
                result[name] = "服务端决定"
                continue
            current = getattr(self, name)
            value, source = self._budget_origins.get(name, (current, f"调用方配置 [{name}]"))
            # dataclasses.replace 可以在组装后改变预算，旧来源只适用于当时的值。
            result[name] = source if value == current else f"调用方配置 [{name}]"
        return result

    def require_credentials(self, model: str) -> None:
        if self.providers and model.startswith("@"):
            name = model[1:].partition("/")[0]
            if problem := self.providers[name].unavailable:
                raise ValueError(f"服务商 {name} 不可用，{problem}。")

    @property
    def provider_id(self):
        return self.model[1:].split("/", 1)[0] if self.providers and self.model.startswith("@") else ""

    @property
    def wire_model(self):
        return self.model.split("/", 1)[1] if self.provider_id else self.model

    @property
    def protocol(self):
        return self.providers[self.provider_id].protocol if self.providers else "openai"

    @property
    def endpoint_id(self):
        return sha256(repr((self.provider_id, self.protocol, self.base_url)).encode()).hexdigest()

    @property
    def model_catalog(self) -> tuple[str, ...]:
        if self.providers:
            names = tuple(f"@{name}/{model}" if name else model
                          for name, entry in self.providers.items() for model in entry.models)
            return (self.model, *(n for n in names if n != self.model)) if self.model in names else names
        return tuple(dict.fromkeys((self.model, *self.fallback_models, *self.model_profiles)))

    @property
    def reasoning_effort(self) -> str | None:
        if self.child_profile:
            return self.child_profile.binding["effort"]
        profile = self.model_profiles.get(self.model)
        return profile.reasoning_effort if profile else None

    @property
    def image_input_supported(self) -> bool:
        """仅当当前模型在已确认的图片模型白名单中才启用图片输入。"""
        return self.model in self.image_models

    @classmethod
    def export_secrets_from_env(cls) -> tuple[str, ...]:
        names = credential_env_names(strict=False)
        values = [os.environ.get(name, "") for name in names]
        try:
            values.extend(value for key, value in _dotenv_entries(".env") if _env_name(key) in names)
        except (OSError, ValueError):
            # 文件读取失败时仍过滤已知的进程凭据。
            pass
        return tuple(dict.fromkeys(form for value in values if value.strip() for form in (value, value.strip())))

    @classmethod
    def session_dir_from_env(cls) -> str:
        env = StartupEnv()
        env.load()
        return cls._session_dir(env, None)

    @staticmethod
    def _session_dir(env: StartupEnv, directory: str | None) -> str:
        if directory is not None:
            if not directory.strip():
                raise ValueError("命令行 [--sessions-dir] 必须是非空路径。")
            return directory
        value = os.environ.get("AGENT_SESSION_DIR", ".agent-sessions").strip()
        if not value:
            raise ValueError(f"{env.source('AGENT_SESSION_DIR')} 必须是非空路径。")
        return value

    @classmethod
    def for_approval(cls, env: StartupEnv, session_dir: str | None) -> ApprovalConfig:
        env.load()
        bash_path = os.environ.get("AGENT_BASH_PATH", "").strip() or None
        if "AGENT_BASH_PATH" not in os.environ:
            # 查看/取消审批保持轻量：只读用户 Bash 默认值，损坏的设置不阻止取消。
            try:
                settings = read_settings(Path.home() / ".coding-agent/settings.json")
            except ValueError:
                settings = {}
            value = settings.get("bashPath")
            if isinstance(value, str) and value.strip():
                bash_path = value.strip()
        return ApprovalConfig(os.environ.get("AGENT_API_KEY", "").strip(),
                              cls._session_dir(env, session_dir), bash_path)

    @classmethod
    def from_env(
        cls, *, workspace: str | None = None, session_dir: str | None = None,
        max_steps: int | None = None, env: StartupEnv | None = None,
        session_scope: Callable[[str], str | None] | None = None,
        trust_project_resources: bool | None = None,
        trust_project_extensions: bool | None = None,
        trust_scope: Path | None = None,
        for_chat: bool = False,
    ) -> "Config":
        """读取启动目录环境，并为新工作区或绑定会话解析运行设置。"""
        env = env if env is not None else StartupEnv()
        env.load()

        user_path = Path.home() / ".coding-agent/settings.json"
        user_settings = read_settings(user_path)

        values = {"harness": startup_profile(user_settings)}
        sources = {}

        def set_value(field: str, value, source: str) -> None:
            values[field] = value
            sources[field] = source

        connection = {name: os.environ.get(name, "").strip()
                      for name in ("AGENT_API_KEY", "AGENT_BASE_URL", "AGENT_MODEL")}
        if not connection["AGENT_MODEL"] and "AGENT_MODEL" not in os.environ:
            model = user_settings.get("model")
            if model is not None:
                if not isinstance(model, str) or not model.strip():
                    raise ValueError(f"{user_path} [model] 必须是非空字符串。")
                connection["AGENT_MODEL"] = model.strip()
                sources["model"] = f"{user_path} [model]"
        providers = _providers(user_path, user_settings)
        legacy = connection.copy()
        if providers and connection["AGENT_MODEL"].startswith("@"):
            provider = providers.get(connection["AGENT_MODEL"][1:].partition("/")[0])
            if not provider:
                raise ValueError("默认服务商未配置。")
            if provider.unavailable:
                raise ValueError(f"默认服务商不可用，{provider.unavailable}。")
            connection.update(AGENT_API_KEY=provider.key, AGENT_BASE_URL=provider.url)
        missing = [name for name, value in connection.items() if not value]
        if missing:
            blanks = [env.source(name) for name in missing if name in os.environ]
            details = f"空白设置：{'、'.join(blanks)}。" if blanks else ""
            raise MissingConnectionError(missing, details)

        session_dir = cls._session_dir(env, session_dir)
        if workspace is None:
            workspace = os.environ.get("AGENT_WORKSPACE", ".").strip()
        project = session_scope(session_dir) if session_scope else workspace

        def apply_settings(path: Path, settings: dict) -> None:
            for key, value in _runtime_settings(path, settings).items():
                if key == "maxOutputTokens" and value is None and not for_chat:
                    raise ValueError(f"{path} [runtime.maxOutputTokens] 必须是正整数。")
                set_value(_RUNTIME_FIELDS[key], value, f"{path} [runtime.{key}]")

        apply_settings(user_path, user_settings)
        if "isolatedPlugins" in user_settings:
            if not isinstance(user_settings["isolatedPlugins"], dict) or user_path.resolve() != user_path:
                raise ValueError("用户隔离插件设置无效或路径重定向")
            values["isolate_plugins"] = True
        runtime_base = {
            name: (values.get(name, getattr(cls, name)), sources.get(name, f"默认值 [{name}]"))
            for name in _RUNTIME_FIELDS.values() if f"AGENT_{name.upper()}" not in os.environ
        }
        if for_chat:
            runtime_base.pop("max_output_tokens", None)
            if "context_token_budget" in runtime_base and "context_token_budget" not in values:
                runtime_base["context_token_budget"] = (100_000, "会话默认总预算")
        if project is not None:
            project_workspace = Path(project).resolve()
            root = project_root(project_workspace)
            if trust_scope is not None and root != trust_scope:
                trust_project_resources = None
                trust_project_extensions = None
            project_extension_decisions(user_settings)
            if project_resource_trust(root, user_settings, trust_project_resources):
                path = project_workspace / ".coding-agent/settings.json"
                apply_settings(path, _project_runtime_settings(path, project_workspace, root))

        for name, parse, expected in (
            ("context_token_budget", int, "整数"),
            ("max_output_tokens", int, "整数"),
            ("context_safety_margin", int, "整数"),
            ("model_max_retries", int, "整数"),
            ("convergence_hints", _boolean, "true 或 false"),
            ("use_summary", _boolean, "true 或 false"),
            ("discovery_tools", _boolean, "true 或 false"),
            ("no_skills", _boolean, "true 或 false"),
            ("enable_skill_commands", _boolean, "true 或 false"),
            ("skill_paths", _paths, "JSON 路径数组"),
        ):
            if name == "max_output_tokens" and for_chat:
                continue
            key = f"AGENT_{name.upper()}"
            if key in os.environ:
                source = env.source(key)
                try:
                    value = parse(os.environ[key].strip())
                except (ValueError, RecursionError):
                    raise ValueError(f"{source} 必须是{expected}。") from None
                set_value(name, value, source)
        for name, setting in (("bash_path", "bashPath"),
                              ("bash_fallback_encoding", "bashFallbackEncoding")):
            key = f"AGENT_{name.upper()}"
            if key in os.environ:
                set_value(name, os.environ[key].strip() or None, env.source(key))
            elif setting in user_settings:
                value = user_settings[setting]
                if value is not None and not isinstance(value, str):
                    raise ValueError(f"{user_path} [{setting}] 必须是字符串或 null。")
                set_value(name, (value or "").strip() or None, f"{user_path} [{setting}]")
        if "AGENT_FALLBACK_MODELS" in os.environ:
            models = (m.strip() for m in os.environ["AGENT_FALLBACK_MODELS"].split(","))
            set_value("fallback_models", tuple(dict.fromkeys(m for m in models if m)),
                      env.source("AGENT_FALLBACK_MODELS"))
        elif "fallbackModels" in user_settings:
            models = user_settings["fallbackModels"]
            if not isinstance(models, list) or any(
                not isinstance(m, str) or not m.strip() or any(c.isspace() for c in m.strip())
                for m in models
            ):
                raise ValueError(f"{user_path} [fallbackModels] 必须是非空模型名称数组。")
            set_value("fallback_models",
                      tuple(dict.fromkeys(m.strip() for m in models)),
                      f"{user_path} [fallbackModels]")
        for key, name in (("subagentModels", "subagent_models"), ("disabledSubagentRoles", "disabled_subagent_roles")):
            if key in user_settings:
                if not isinstance(user_settings[key], list):
                    raise ValueError(f"{key} 必须是名称数组。")
                set_value(name, tuple(user_settings[key]), f"{user_path} [{key}]")
        for key, name in (("autoDelegate", "auto_delegate"),
                          ("maxModelRequests", "max_model_requests"), ("maxToolCalls", "max_tool_calls"),
                          ("maxActiveSeconds", "max_active_seconds"), ("maxParallelCalls", "max_parallel_calls"),
                          ("securityAudit", "security_audit")):
            if key in user_settings:
                set_value(name, user_settings[key], f"{user_path} [{key}]")
        profiles = _model_profiles(user_path, user_settings)
        set_value("model_profiles", profiles, f"{user_path} [models]")
        if "AGENT_IMAGE_MODELS" in os.environ:
            models = (m.strip() for m in os.environ["AGENT_IMAGE_MODELS"].split(","))
            set_value("image_models", tuple(dict.fromkeys(m for m in models if m)),
                      env.source("AGENT_IMAGE_MODELS"))
        else:
            set_value("image_models", tuple(name for name, profile in profiles.items() if profile.image_input),
                      f"{user_path} [models.imageInput]")
        if max_steps is not None:
            set_value("max_steps", max_steps, "命令行 [--max-steps]")
        if for_chat:
            if "context_token_budget" not in values:
                set_value("context_token_budget", 100_000, "会话默认总预算")
            set_value("max_output_tokens", None, "服务端决定")
            values["_chat_budget"] = True
        if values.get("max_output_tokens") is None:
            sources["output_token_reserve"] = "会话默认输出预留" if for_chat else "本地输出预留"
        budget_origins = {name: (values.get(name, getattr(cls, name)), sources.get(name, f"默认值 [{name}]"))
                          for name in BUDGET_FIELDS}

        if providers:
            if all(legacy.values()) and not legacy["AGENT_MODEL"].startswith("@"):
                names = dict.fromkeys((legacy["AGENT_MODEL"], *values.get("fallback_models", ()), *profiles))
                if any(n.startswith("@") for n in names):
                    raise ValueError("多服务商模式中 @ 前缀保留给服务商。")
                providers[""] = Provider("openai", legacy["AGENT_BASE_URL"], legacy["AGENT_API_KEY"],
                    {n: replace(profiles.get(n, ModelProfile()), image_input=n in values["image_models"])
                     for n in names})
            values["providers"] = providers
        try:
            return cls(
                api_key=connection["AGENT_API_KEY"], base_url=connection["AGENT_BASE_URL"],
                model=connection["AGENT_MODEL"], workspace=project if project is not None else workspace,
                session_dir=session_dir, trust_project_resources=trust_project_resources,
                trust_project_extensions=trust_project_extensions, _budget_origins=budget_origins, _runtime_base=runtime_base, **values,
            )
        except _ConfigError as exc:
            origins = "、".join(sources.get(name, f"默认值 [{name}]") for name in exc.fields)
            raise ValueError(f"{origins}：{exc}") from None
