"""工作区绑定，跨项目时不携带原项目的一次性授权。"""

from pathlib import Path

from coding_agent.host.config import Config


def bind_workspace(config: Config, workspace: str) -> Config:
    path = Path(workspace).resolve()
    if not path.is_dir():
        raise ValueError("工作区不存在或不是目录。")
    return config.for_workspace(path)


def shell_path(config):
    return (config.bash_options.shell_path if config.bash_options is not None else None) or config.bash_path
