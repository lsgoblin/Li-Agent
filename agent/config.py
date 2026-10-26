"""运行时配置。

约定：所有可调参数集中在这里，其它模块不直接读环境变量。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"


def load_dotenv(path: str | Path = ".env") -> None:
    """把 .env 读进环境变量，已存在的变量不覆盖。"""
    p = Path(path)
    if not p.is_file():
        return
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


@dataclass(frozen=True)
class Config:
    api_key: str
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    # 单次任务的步数上限，超过即终止并如实报告未完成
    max_steps: int = 40
    # 连续多少次相同工具调用或相同错误视为无进展
    no_progress_limit: int = 3
    # 工作目录白名单的根，工具只能操作它下面的路径
    workspace: str = "."

    @classmethod
    def from_env(cls) -> "Config":
        load_dotenv()
        api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError(
                "缺少 DEEPSEEK_API_KEY。把 .env.example 复制成 .env 并填好 key。"
            )
        return cls(
            api_key=api_key,
            base_url=os.environ.get("DEEPSEEK_BASE_URL", DEFAULT_BASE_URL).strip(),
            model=os.environ.get("DEEPSEEK_MODEL", DEFAULT_MODEL).strip(),
            workspace=os.environ.get("AGENT_WORKSPACE", ".").strip(),
        )
