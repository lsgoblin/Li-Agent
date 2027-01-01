"""Run inside WSL so the legacy Windows launcher outlives inherited pipes."""
import asyncio
import base64
import os
import sys


def write_all(data):
    view = memoryview(data)
    while view:
        written = os.write(1, view)
        if written <= 0:
            raise OSError("WSL output pipe stopped accepting bytes")
        view = view[written:]


async def main(command):
    from coding_agent.host.shell.local_bash import execute_local
    async def on_data(data):
        await asyncio.to_thread(write_all, data)
    # 外层宿主管理用户指定的时限，内层不能提前截断长命令。
    result = await execute_local(command, os.getcwd(), on_data=on_data, timeout=None)
    code = result["exit_code"]
    return code if code is not None and code >= 0 else 128 - (code or 0)


def run(encoded_command):
    if sys.version_info < (3, 12):
        raise SystemExit("Legacy WSL supervision requires Python 3.12+ inside WSL; use Git Bash or upgrade WSL Python.")
    command = base64.b64decode(encoded_command, validate=True).decode("utf-8")
    try:
        code = asyncio.run(main(command))
    except asyncio.CancelledError:
        code = 130
    raise SystemExit(code)


if __name__ == "__main__":
    from pathlib import Path

    # The legacy launcher uses isolated Python, without site or workspace imports.
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    run(sys.argv[1])
