"""生成 Typer 补全脚本，不修改 Shell 配置和执行策略。"""

import os
from pathlib import Path

import typer
from typer.completion import completion_init, get_completion_script

from coding_agent.core.disk import staged_write


def completion(shell: str | None, install: bool) -> None:
    shell = shell or Path(os.environ.get("SHELL", "")).name
    suffix = {"zsh": "zsh", "bash": "bash", "fish": "fish", "pwsh": "ps1", "powershell": "ps1"}.get(shell)
    if not suffix:
        raise typer.BadParameter("请用 --shell 指定 bash、zsh、fish、pwsh 或 powershell。")
    script = get_completion_script(prog_name="li-agent", complete_var="_LI_AGENT_COMPLETE", shell=shell)
    if not install:
        typer.echo(script)
        return
    filename = f".coding-agent/completions/li-agent.{suffix}"
    target = Path.home() / filename
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with staged_write(target, (script + "\n").encode()) as temporary:
            os.link(temporary, target)
    except FileExistsError:
        typer.echo("补全文件已存在，未覆盖。", err=True)
        raise typer.Exit(2) from None
    except OSError:
        typer.echo("补全文件创建失败，可用 --show-completion 查看脚本。", err=True)
        raise typer.Exit(2) from None
    load = "." if suffix == "ps1" else "source"
    typer.echo(f"已写入 ~/{filename}。在当前 Shell 加载：{load} ~/{filename}")
