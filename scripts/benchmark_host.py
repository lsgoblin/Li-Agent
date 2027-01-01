"""Offline host preview samples in milliseconds. Compare field digests on the same machine."""

import asyncio
import json
import os
import sys
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from coding_agent.core.builtin_commands import visible_commands
from coding_agent.harness.builder import AgentBuilder
from coding_agent.sdk import Config


def digest(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


async def describe(cfg, delegation):
    rt = await AgentBuilder.build(cfg)
    async with rt.turn(
        [{"role": "user", "content": "核对记录"}],
        delegation=delegation,
        activate=False,
        discover_mcp=False,
    ) as caps:
        text = caps.prompt[0].replace(Path(cfg.workspace).as_posix(), "<workspace>")
        sections = [
            asdict(replace(s, text="<environment>") if s.name == "environment" else s)
            for s in caps.preview.sections
        ]
        return {
            "preset": rt.config.preset_digest,
            "tools": caps.registry.names(),
            "declarations": digest(caps.registry.schemas()),
            "prompt": digest(text),
            "sections": digest(sections),
            "origins": [info.source for info in caps.tool_info.values()],
            "commands": list(visible_commands(rt.config).items()),
        }


async def run(base, samples):
    (base / "project/.git").mkdir(parents=True)
    data = {}
    cfg = Config(
        "unused",
        "http://127.0.0.1:1",
        "offline",
        workspace=str(base / "project"),
        session_dir=str(base / "sessions"),
    )
    enabled = ("builtin.filesystem", "builtin.search", "builtin.todo")
    for name, changes in [
        ("default", {}),
        ("coding", {"preset": "coding"}),
        ("minimal", {"preset": "minimal"}),
        ("review", {"preset": "review"}),
        ("review_search", {"preset": "review", "discovery_tools": True}),
        ("coding_delegate", {"preset": "coding", "discovery_tools": True}),
        ("todo_on", {"enabled_plugins": enabled, "discovery_tools": True}),
        (
            "todo_off",
            {
                "enabled_plugins": enabled,
                "disabled_plugins": ("builtin.todo",),
                "discovery_tools": True,
            },
        ),
    ]:
        result = await describe(replace(cfg, **changes), name == "coding_delegate")
        data[name] = {field: digest(value) for field, value in result.items()}
    times = []
    for _ in range(samples):
        start = perf_counter()
        rt = await AgentBuilder.build(cfg)
        async with rt.turn(
            [{"role": "user", "content": "核对记录"}],
            activate=False,
            discover_mcp=False,
        ) as caps:
            caps.prompt[0], caps.registry.schemas(), list(caps.registry.names())
        times.append(round((perf_counter() - start) * 1000, 4))
    print(json.dumps({"cases": data, "ms": times}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        home = Path(directory) / "home"
        home.mkdir()
        os.environ.update(HOME=str(home), USERPROFILE=str(home))
        asyncio.run(
            run(Path(directory).resolve(), int(sys.argv[1]) if len(sys.argv) > 1 else 5)
        )
