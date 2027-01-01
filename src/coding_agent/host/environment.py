from dataclasses import dataclass
from pathlib import Path
from platform import system

from coding_agent.host.shell.local_bash import resolve_bash


@dataclass(frozen=True)
class Environment:
    workspace: Path
    tools: tuple[str, ...]

    def render(self, bash_path):
        lines = [f"Workspace: {self.workspace.as_posix()}", f"OS: {system()}"]
        if "bash" in self.tools:
            try:
                lines.append(f"Bash: {resolve_bash(bash_path).as_posix()}")
            except (OSError, ValueError, RuntimeError):
                lines.append("Bash unavailable (Bash 不可用). Check AGENT_BASH_PATH.")
        return "\n".join(lines)
