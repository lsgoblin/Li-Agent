"""CTX-05 真实端点与长会话探针（仅合成内容，工作区/会话均在测试根内）。

手动运行，不属于 pytest 收集范围。默认读取环境变量：
  CTX05_ENV_FILE   含 AGENT_* 的 .env 文件，默认 D:/test/coding-agent/.env
  CTX05_WORKSPACE  合成工作区，默认 <repo>/live-workspace
  CTX05_SESSIONS   会话目录，默认 <repo>/live-sessions

用法（从仓库根运行，PYTHONPATH 指向 src 与根）：
  $env:PYTHONPATH="<repo>/src;<repo>"
  python tests/manual/probe_context_window.py <scenario>

场景：
  ping    单次最小调用，确认端点可用并记录 usage。
  usage   单次较大合成输入，记录实际 prompt_tokens 与本地粗估的差异。
  long    多轮真实长会话，观察自动摘要/压缩与视图。
  compact 真实会话后手动 compact，再追问，检查历史、摘要用量与后续视图。
  resume  创建受限会话后恢复，检查旧工具不重放、旧消息前缀不变。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKSPACE = Path(os.environ.get("CTX05_WORKSPACE", ROOT / "live-workspace"))
SESSIONS = Path(os.environ.get("CTX05_SESSIONS", ROOT / "live-sessions"))
ENV_FILE = Path(os.environ.get("CTX05_ENV_FILE", "D:/test/coding-agent/.env"))

sys.path.insert(0, str(ROOT / "src"))


def load_config(*, budget: int | None = None, max_output: int | None = None,
                margin: int | None = None, max_steps: int | None = None):
    from coding_agent.host.config import Config, load_dotenv

    load_dotenv(ENV_FILE)
    if budget is not None:
        os.environ["AGENT_CONTEXT_TOKEN_BUDGET"] = str(budget)
    if max_output is not None:
        os.environ["AGENT_MAX_OUTPUT_TOKENS"] = str(max_output)
    if margin is not None:
        os.environ["AGENT_CONTEXT_SAFETY_MARGIN"] = str(margin)
    from dataclasses import replace

    config = Config.from_env(
        workspace=str(WORKSPACE), session_dir=str(SESSIONS), max_steps=max_steps,
        trust_project_resources=False,
    )
    return replace(config, no_skills=True)


def summary_line(config, label: str) -> dict:
    return {
        "label": label,
        "model": config.model,
        "context_token_budget": config.context_token_budget,
        "max_output_tokens": config.max_output_tokens,
        "context_safety_margin": config.context_safety_margin,
        "input_token_budget": config.input_token_budget,
    }


async def run_with_recorder(task: str, config):
    """运行任务，记录每次模型请求的视图与 usage（主请求与摘要分开）。"""
    from coding_agent.host import runtime as app

    records: list[dict] = []
    real = app.requests.stream_chat

    async def observed(messages, schemas, **kwargs):
        record = {
            "kind": "summary" if not schemas else "main",
            "messages": deepcopy(messages),
            "schemas": deepcopy(schemas),
            "max_tokens": kwargs.get("max_tokens"),
        }
        records.append(record)
        response = real(messages, schemas, **kwargs)
        try:
            async for event in response:
                if event.kind == "usage" and event.usage is not None:
                    record["usage"] = {
                        "prompt_tokens": event.usage.prompt_tokens,
                        "completion_tokens": event.usage.completion_tokens,
                    }
                yield event
        finally:
            await response.aclose()

    app.requests.stream_chat = observed
    try:
        state = await app.run_task(task, config)
    finally:
        app.requests.stream_chat = real
    return state, records


async def ping() -> None:
    config = load_config(max_steps=1)
    print(json.dumps(summary_line(config, "ping"), ensure_ascii=False))
    state, records = await run_with_recorder(
        "Do not call any tools. Reply with exactly ACK-CTX05.", config,
    )
    print(json.dumps({
        "finished": state.finished,
        "stop_reason": state.stop_reason,
        "step": state.step,
        "tokens_in": state.tokens_in,
        "tokens_out": state.tokens_out,
        "requests": [
            {"kind": r["kind"], "usage": r.get("usage"), "message_count": len(r["messages"])}
            for r in records
        ],
        "last_content": (state.messages[-1].get("content") or "")[:80],
    }, ensure_ascii=False))


async def usage() -> None:
    from coding_agent.core.context import estimate_prompt_tokens

    config = load_config(max_steps=1)
    print(json.dumps(summary_line(config, "usage"), ensure_ascii=False))
    payload = "".join(f"line-{i:05d}: deterministic synthetic context padding\n" for i in range(1600))
    task = (
        "The user message below is synthetic padding for an input-size probe. "
        "Do not call any tools. Reply with exactly ACK-USAGE.\n\n" + payload
    )
    state, records = await run_with_recorder(task, config)
    main = next((r for r in records if r["kind"] == "main"), None)
    estimated = estimate_prompt_tokens(main["messages"], tools=main["schemas"]) if main else None
    actual = main.get("usage") if main else None
    print(json.dumps({
        "finished": state.finished,
        "stop_reason": state.stop_reason,
        "step": state.step,
        "tokens_in": state.tokens_in,
        "tokens_out": state.tokens_out,
        "payload_chars": len(payload),
        "estimated_prompt_tokens": estimated,
        "actual_usage": actual,
        "estimate_over_actual": (
            round(estimated / actual["prompt_tokens"], 3)
            if estimated and actual and actual["prompt_tokens"] else None
        ),
        "last_content": (state.messages[-1].get("content") or "")[:80],
    }, ensure_ascii=False))


async def long() -> None:
    from coding_agent.core.context import group_messages, estimate_prompt_tokens

    # 缩小预算以在低成本下强制触发摘要；这是配置总预算，不是模型窗口。
    config = load_config(budget=60_000, max_output=4_000, margin=4_000, max_steps=10)
    from dataclasses import replace as _replace
    config = _replace(config, no_progress_limit=10)
    print(json.dumps(summary_line(config, "long"), ensure_ascii=False))
    (WORKSPACE / "note.txt").write_text(
        "".join(f"row-{i:05d}: stable synthetic note line for long-session probe\n" for i in range(150)),
        encoding="utf-8",
    )
    task = (
        'Call read exactly once per response with exactly these arguments: '
        '{"path":"note.txt","offset":1,"limit":150}. '
        "Wait for the tool result before the next response. "
        "Do not change the arguments and do not call any other tool. "
        "After exactly 8 read calls have completed, reply with exactly DONE-CTX05."
    )
    state, records = await run_with_recorder(task, config)
    main = [r for r in records if r["kind"] == "main"]
    summaries = [r for r in records if r["kind"] == "summary"]
    main_prompt = sum((r.get("usage") or {}).get("prompt_tokens", 0) for r in main)
    summary_prompt = sum((r.get("usage") or {}).get("prompt_tokens", 0) for r in summaries)
    groups = group_messages(state.messages)
    tool_ids = [m.get("tool_call_id") for m in state.messages if m["role"] == "tool"]
    summary_text = state.summary
    views = []
    for r in main:
        content = json.dumps(r["messages"], ensure_ascii=False)
        views.append({
            "message_count": len(r["messages"]),
            "has_summary_marker": "历史摘要数据" in content,
            "estimated": estimate_prompt_tokens(r["messages"], tools=r["schemas"]),
        })
    print(json.dumps({
        "finished": state.finished,
        "stop_reason": state.stop_reason,
        "step": state.step,
        "tokens_in": state.tokens_in,
        "tokens_out": state.tokens_out,
        "main_requests": len(main),
        "summary_requests": len(summaries),
        "main_prompt_tokens": main_prompt,
        "summary_prompt_tokens": summary_prompt,
        "tokens_in_minus_main": state.tokens_in - main_prompt,
        "summary_present": bool(summary_text),
        "summary_until": state.summary_until,
        "summary_error": state.summary_error,
        "summary_chars": len(summary_text),
        "history_message_count": len(state.messages),
        "history_group_count": len(groups),
        "tool_result_count": len(tool_ids),
        "duplicate_tool_ids": len(tool_ids) - len(set(tool_ids)),
        "views": views,
        "last_content": (state.messages[-1].get("content") or "")[:120],
        "session_id": state.session_id,
    }, ensure_ascii=False))


async def resume() -> None:
    """创建 max_steps 会话并恢复，检查旧工具结果不重放、旧消息前缀不变。"""
    from coding_agent.host import runtime as app
    from coding_agent.host.session.store import SessionStore
    from dataclasses import replace as _replace

    config = load_config(budget=60_000, max_output=4_000, margin=4_000, max_steps=5)
    config = _replace(config, no_progress_limit=10)
    session_id = os.environ.get("CTX05_SESSION_ID")
    if not session_id:
        (WORKSPACE / "note.txt").write_text(
            "".join(f"row-{i:05d}: stable synthetic note line for resume probe\n" for i in range(150)),
            encoding="utf-8",
        )
        task = (
            'Call read exactly once per response with exactly these arguments: '
            '{"path":"note.txt","offset":1,"limit":150}. '
            "Wait for the tool result before the next response. "
            "Do not change the arguments and do not call any other tool. "
            "After exactly 8 read calls have completed, reply with exactly DONE-CTX05."
        )
        first, _ = await run_with_recorder(task, _replace(config, max_steps=4))
        session_id = first.session_id
        print(json.dumps({
            "created_session": session_id,
            "initial_stop_reason": first.stop_reason,
            "initial_step": first.step,
            "initial_messages": len(first.messages),
        }, ensure_ascii=False))
    store = SessionStore(config.session_dir)
    before = store.load(session_id)
    old_prefix = deepcopy(before.messages)
    old_tool_ids = [m.get("tool_call_id") for m in old_prefix if m["role"] == "tool"]
    state, records = await run_with_recorder_resume(session_id, config)
    new_tool_ids = [m.get("tool_call_id") for m in state.messages if m["role"] == "tool"]
    main_records = [r for r in records if r["kind"] == "main"]
    main_content = json.dumps(main_records[-1]["messages"], ensure_ascii=False) if main_records else ""
    print(json.dumps({
        "session_id": session_id,
        "finished": state.finished,
        "stop_reason": state.stop_reason,
        "step": state.step,
        "old_message_count": len(old_prefix),
        "new_message_count": len(state.messages),
        "prefix_preserved": state.messages[:len(old_prefix)] == old_prefix,
        "old_tool_count": len(old_tool_ids),
        "new_tool_count": len(new_tool_ids),
        "old_tools_replayed": any(new_tool_ids.count(i) > 1 for i in old_tool_ids),
        "main_requests": len(main_records),
        "summary_requests": sum(1 for r in records if r["kind"] == "summary"),
        "summary_present": bool(state.summary),
        "summary_until": state.summary_until,
        "summary_error": state.summary_error,
        "summary_chars": len(state.summary),
        "main_view_has_summary_marker": "历史摘要数据" in main_content,
        "main_view_messages": len(main_records[-1]["messages"]) if main_records else None,
        "row00000_occurrences_in_main_view": main_content.count("row-00000"),
    }, ensure_ascii=False))


async def run_with_recorder_resume(session_id: str, config):
    from coding_agent.host import runtime as app

    records: list[dict] = []
    real = app.requests.stream_chat

    async def observed(messages, schemas, **kwargs):
        record = {"kind": "summary" if not schemas else "main", "messages": deepcopy(messages)}
        records.append(record)
        response = real(messages, schemas, **kwargs)
        try:
            async for event in response:
                if event.kind == "usage" and event.usage is not None:
                    record["usage"] = {"prompt_tokens": event.usage.prompt_tokens}
                yield event
        finally:
            await response.aclose()

    app.requests.stream_chat = observed
    try:
        state = await app.resume_task(session_id, config)
    finally:
        app.requests.stream_chat = real
    return state, records


async def compact() -> None:
    """真实长会话 + 手动 compact + 追问，验证摘要、历史与后续视图。"""
    from dataclasses import replace as _replace
    from coding_agent.host import runtime as app
    from coding_agent.host.session.store import SessionStore

    config = load_config(budget=52_000, max_output=4_000, margin=4_000, max_steps=6)
    config = _replace(config, no_progress_limit=10)
    print(json.dumps(summary_line(config, "compact"), ensure_ascii=False))
    (WORKSPACE / "note.txt").write_text(
        "".join(f"row-{i:05d}: stable synthetic note line for compact probe\n" for i in range(150)),
        encoding="utf-8",
    )
    task = (
        'Call read exactly once per response with exactly these arguments: '
        '{"path":"note.txt","offset":1,"limit":150}. '
        "Wait for the tool result before the next response. "
        "Do not change the arguments and do not call any other tool. "
        "After exactly 4 read calls have completed, reply with exactly DONE-CTX05."
    )
    state, run_records = await run_with_recorder(task, config)
    before_messages = deepcopy(state.messages)
    before_in, before_out = state.tokens_in, state.tokens_out
    run_main_prompt = sum((r.get("usage") or {}).get("prompt_tokens", 0)
                          for r in run_records if r["kind"] == "main")

    compact_records: list[dict] = []
    real = app.requests.stream_chat

    async def observed(messages, schemas, **kwargs):
        record = {"kind": "summary" if not schemas else "main",
                  "messages": deepcopy(messages), "schemas": deepcopy(schemas)}
        compact_records.append(record)
        response = real(messages, schemas, **kwargs)
        try:
            async for event in response:
                if event.kind == "usage" and event.usage is not None:
                    record["usage"] = {"prompt_tokens": event.usage.prompt_tokens,
                                       "completion_tokens": event.usage.completion_tokens}
                yield event
        finally:
            await response.aclose()

    app.requests.stream_chat = observed
    try:
        compacted = await app.compact_session(state.session_id, config)
    finally:
        app.requests.stream_chat = real
    summary_prompt = sum((r.get("usage") or {}).get("prompt_tokens", 0) for r in compact_records)
    summary_completion = sum((r.get("usage") or {}).get("completion_tokens", 0) for r in compact_records)

    follow_records: list[dict] = []
    real = app.requests.stream_chat

    async def follow_observed(messages, schemas, **kwargs):
        record = {"kind": "summary" if not schemas else "main",
                  "messages": deepcopy(messages), "schemas": deepcopy(schemas)}
        follow_records.append(record)
        response = real(messages, schemas, **kwargs)
        try:
            async for event in response:
                if event.kind == "usage" and event.usage is not None:
                    record["usage"] = {"prompt_tokens": event.usage.prompt_tokens}
                yield event
        finally:
            await response.aclose()

    app.requests.stream_chat = follow_observed
    try:
        followed = await app.submit_turn(
            state.session_id,
            "Do not call any tools. Reply with exactly FOLLOWUP-CTX05.",
            config,
        )
    finally:
        app.requests.stream_chat = real

    follow_main = next((r for r in follow_records if r["kind"] == "main"), None)
    follow_content = json.dumps(follow_main["messages"], ensure_ascii=False) if follow_main else ""
    print(json.dumps({
        "initial_finished": state.finished,
        "initial_stop_reason": state.stop_reason,
        "initial_step": state.step,
        "initial_messages": len(before_messages),
        "initial_tokens_in": before_in,
        "initial_run_main_prompt": run_main_prompt,
        "compact_requests": len(compact_records),
        "summary_present": bool(compacted.summary),
        "summary_until": compacted.summary_until,
        "summary_error": compacted.summary_error,
        "summary_chars": len(compacted.summary),
        "history_preserved": compacted.messages == before_messages,
        "compacted_message_count": len(compacted.messages),
        "tokens_in_delta": compacted.tokens_in - before_in,
        "tokens_out_delta": compacted.tokens_out - before_out,
        "summary_prompt_tokens": summary_prompt,
        "summary_completion_tokens": summary_completion,
        "summary_usage_matches_delta": (
            compacted.tokens_in - before_in == summary_prompt
            and compacted.tokens_out - before_out == summary_completion
        ),
        "followup_finished": followed.finished,
        "followup_content": (followed.messages[-1].get("content") or "")[:80],
        "followup_view_messages": len(follow_main["messages"]) if follow_main else None,
        "followup_view_has_summary_marker": "历史摘要数据" in follow_content,
        "followup_row00000_occurrences": follow_content.count("row-00000"),
        "session_id": state.session_id,
    }, ensure_ascii=False))


SCENARIOS = {"ping": ping, "usage": usage, "long": long, "resume": resume, "compact": compact}


def main() -> None:
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    SESSIONS.mkdir(parents=True, exist_ok=True)
    name = sys.argv[1] if len(sys.argv) > 1 else "ping"
    if name not in SCENARIOS:
        raise SystemExit(f"未知场景：{name}")
    asyncio.run(SCENARIOS[name]())


if __name__ == "__main__":
    main()
