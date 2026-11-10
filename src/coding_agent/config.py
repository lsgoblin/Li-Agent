"""编程助手应用配置。

约定：所有可调参数集中在这里，其它模块不直接读环境变量。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# 保留原应用默认值；通用协议适配器不选择提供商或默认模型。
DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-flash"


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


def load_dotenv(path: str | Path = ".env") -> None:
    """把 .env 读进环境变量，已存在的变量不覆盖。"""
    for key, value in _dotenv_entries(path):
        os.environ.setdefault(key, value)


@dataclass(frozen=True)
class Config:
    api_key: str = field(repr=False)
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    max_steps: int = 40
    no_progress_limit: int = 3
    # 文件工具的工作区根目录，也是 Bash 的初始目录。
    workspace: str = "."
    session_dir: str = ".agent-sessions"

    context_token_budget: int = 40_000
    max_output_tokens: int = 4_000
    context_safety_margin: int = 4_000
    use_summary: bool = True
    bash_path: str | None = None
    bash_fallback_encoding: str | None = None
    discovery_tools: bool = False
    fallback_models: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for name in ("base_url", "model"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} 必须是非空字符串。")
        if (not isinstance(self.fallback_models, tuple)
            or any(not isinstance(m, str) or not m.strip() or any(c.isspace() for c in m)
                   for m in self.fallback_models)):
            raise ValueError("fallback_models 必须是非空模型名称的元组。")
        if not isinstance(self.session_dir, str) or not self.session_dir.strip():
            raise ValueError("session_dir 必须是非空路径。")
        if type(self.use_summary) is not bool:
            raise ValueError("use_summary 必须是布尔值。")
        if type(self.discovery_tools) is not bool:
            raise ValueError("discovery_tools 必须是布尔值。")
        if self.bash_fallback_encoding is not None:
            try:
                b"\x00".decode(self.bash_fallback_encoding, errors="replace")
            except LookupError as exc:
                raise ValueError("AGENT_BASH_FALLBACK_ENCODING 必须是有效的文本编码。") from exc
        for name in (
            "max_steps",
            "no_progress_limit",
            "context_token_budget",
            "max_output_tokens",
            "context_safety_margin",
        ):
            value = getattr(self, name)
            minimum = 0 if name == "context_safety_margin" else 1
            if type(value) is not int or value < minimum:
                raise ValueError(
                    f"{name} 必须是大于等于 {minimum} 的整数。"
                )

        if self.input_token_budget < 1:
            raise ValueError(
                "context_token_budget 必须大于输出上限与安全余量之和。"
            )

    @property
    def input_token_budget(self) -> int:
        return (
            self.context_token_budget
            - self.max_output_tokens
            - self.context_safety_margin
        )

    @classmethod
    def export_secrets_from_env(cls) -> tuple[str, ...]:
        names = ("AGENT_API_KEY", "DEEPSEEK_API_KEY")
        values = [os.environ.get(name, "") for name in names]
        values.extend(value for key, value in _dotenv_entries(".env") if key in names)
        return tuple(value for value in values if value)

    @classmethod
    def session_dir_from_env(cls) -> str:
        load_dotenv()
        directory = os.environ.get("AGENT_SESSION_DIR", ".agent-sessions").strip()
        if not directory:
            raise ValueError("AGENT_SESSION_DIR 必须是非空路径。")
        return directory

    @classmethod
    def from_env(cls) -> "Config":
        load_dotenv()
        api_key = os.environ.get("AGENT_API_KEY", os.environ.get("DEEPSEEK_API_KEY", "")).strip()
        if not api_key:
            raise RuntimeError(
                "缺少 DEEPSEEK_API_KEY 或 AGENT_API_KEY。把 .env.example 复制成 .env 并填好 key。"
            )

        summary_switch = os.environ.get(
            "AGENT_USE_SUMMARY", "true"
        ).strip().lower()
        if summary_switch not in ("true", "false"):
            raise ValueError("AGENT_USE_SUMMARY 必须是 true 或 false。")
        discovery_switch = os.environ.get("AGENT_DISCOVERY_TOOLS", "false").strip().lower()
        if discovery_switch not in ("true", "false"):
            raise ValueError("AGENT_DISCOVERY_TOOLS 必须是 true 或 false。")

        return cls(
            api_key=api_key,
            base_url=os.environ.get("AGENT_BASE_URL", os.environ.get("DEEPSEEK_BASE_URL", DEFAULT_BASE_URL)).strip(),
            model=os.environ.get("AGENT_MODEL", os.environ.get("DEEPSEEK_MODEL", DEFAULT_MODEL)).strip(),
            workspace=os.environ.get("AGENT_WORKSPACE", ".").strip(),
            session_dir=cls.session_dir_from_env(),
            context_token_budget=int(
                os.environ.get("AGENT_CONTEXT_TOKEN_BUDGET", "40000")
            ),
            max_output_tokens=int(
                os.environ.get("AGENT_MAX_OUTPUT_TOKENS", "4000")
            ),
            context_safety_margin=int(
                os.environ.get("AGENT_CONTEXT_SAFETY_MARGIN", "4000")
            ),
            use_summary=summary_switch == "true",
            bash_path=os.environ.get("AGENT_BASH_PATH", "").strip() or None,
            bash_fallback_encoding=os.environ.get("AGENT_BASH_FALLBACK_ENCODING", "").strip() or None,
            discovery_tools=discovery_switch == "true",
            fallback_models=tuple(dict.fromkeys(m.strip() for m in os.environ.get(
                "AGENT_FALLBACK_MODELS", "").split(",") if m.strip())),
        )
