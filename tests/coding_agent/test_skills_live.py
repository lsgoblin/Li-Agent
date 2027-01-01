"""真实 API 首日闭环；以请求、read 轨迹和产物独立判定。"""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import json
import shutil
from uuid import uuid4

import pytest

from coding_agent.host import runtime as app
from coding_agent.host.session.export import redact
from coding_agent.host.session.store import SessionStore


@pytest.mark.parametrize("explicit", [False, True], ids=["auto", "explicit-hidden"])
async def test_skills_real_api(api_config, monkeypatch, tmp_path, explicit):
    root = Path(__file__).resolve().parents[2]
    evidence = root / "evals/results/20261115-skills" / ("explicit" if explicit else "auto") / uuid4().hex
    evidence.mkdir(parents=True)
    work, home = tmp_path / "workspace", tmp_path / "home"
    work.mkdir(parents=True)
    home.mkdir()
    skill_root = tmp_path / "authorized/receipt"
    shutil.copytree(root / "tests/fixtures/skills/receipt", skill_root)
    path = skill_root / "SKILL.md"
    if explicit:
        path.write_text(path.read_text(encoding="utf-8").replace("allowed-tools:", "disable-model-invocation: true\nallowed-tools:"), encoding="utf-8")
    monkeypatch.setattr(Path, "home", lambda: home)
    config = replace(api_config, workspace=str(work), no_skills=True, skill_paths=(str(skill_root),),
                     session_dir=str(evidence / "sessions"), max_steps=12, use_summary=False)
    requests, events = [], []
    original = app.requests.stream_chat
    async def capture(messages, tools, **kwargs):
        requests.append(deepcopy(messages))
        async for event in original(messages, tools, **kwargs):
            yield event
    monkeypatch.setattr(app.requests, "stream_chat", capture)
    def observe(event):
        if event.kind in ("tool_start", "tool_end", "run_end"):
            events.append({"kind": event.kind, "step": event.step, "data": str(event.data)})
    task = "/skill:receipt 归档编号 QX-204" if explicit else "请按照现有票据归档规范生成回执文件，归档编号 QX-204。"
    task += " 仅使用 read 和 write 工具完成，不调用 Bash。"
    state = None
    try:
        state = await app.run_task(task, config, on_event=observe)
        assert state.finished, state.stop_reason
        assert (work / "receipt.txt").read_text(encoding="utf-8") == "SKILLS-REF-CEDAR-729|QX-204\n"
        first = requests[0][0]["content"]
        assert (root / ".AGENTS.md").as_posix() not in first
        assert "SKILLS-BODY-ALDER-418" not in first and "SKILLS-REF-CEDAR-729" not in first
        assert ("<available_skills>" in first) is not explicit
        calls = [c for m in state.messages for c in m.get("tool_calls", [])]
        reads = [json.loads(c["function"]["arguments"])["path"] for c in calls if c["function"]["name"] == "read"]
        assert any(p.replace("\\", "/").endswith("references/format.txt") for p in reads)
        if not explicit:
            assert any(p.replace("\\", "/").endswith("receipt/SKILL.md") for p in reads)
        else:
            assert "<original_input>/skill:receipt" in state.messages[0]["content"]
            assert "SKILLS-BODY-ALDER-418" in requests[0][1]["content"]
        assert all(c["function"]["name"] != "bash" for c in calls)
        assert SessionStore(config.session_dir).load(state.session_id).messages == state.messages
    finally:
        shutil.copytree(work, evidence / "workspace")
        shutil.copytree(skill_root, evidence / "skill-snapshot")
        evidence.joinpath("requests.json").write_text(json.dumps(redact(requests, (config.api_key,)), ensure_ascii=False, indent=2), encoding="utf-8")
        evidence.joinpath("events.json").write_text(json.dumps(redact(events, (config.api_key,)), ensure_ascii=False, indent=2), encoding="utf-8")
        evidence.joinpath("result.json").write_text(json.dumps({"session_id": state.session_id if state else None,
            "stop_reason": state.stop_reason if state else None, "finished": state.finished if state else None}, indent=2), encoding="utf-8")
