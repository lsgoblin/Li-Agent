"""限定在临时只读资料的模型长程验收。"""

from dataclasses import replace

from coding_agent.host import runtime as app


async def test_convergence_live_delivery(api_config, tmp_path, monkeypatch):
    config = replace(api_config, workspace=str(tmp_path), no_skills=True, no_progress_limit=4,
                     convergence_hints=True, max_steps=26, use_summary=False, max_output_tokens=2000)
    monkeypatch.setattr("coding_agent.host.prompt.Path.home", lambda: tmp_path / "home")
    for n in range(1, 17):
        (tmp_path / f"{n}.txt").write_text(f"批次 {n} 金额 {n} 元", encoding="utf-8")
    requests = []
    stream = app.requests.stream_chat

    async def observe(messages, schemas, **kwargs):
        requests.append("运行提示：" in messages[-1]["content"])
        async for event in stream(messages, [s for s in schemas if s["function"]["name"] == "read"], **kwargs):
            yield event

    monkeypatch.setattr(app.requests, "stream_chat", observe)
    state = await app.run_task(
        "执行逐批审计。严格每轮只调用一次 read，只传 path。先依次读 1.txt 到 16.txt 共16份文件，"
        "第17轮和第18轮各再读一次 16.txt，要求末笔必须有三次独立读取记录。"
        "核验后无需再读。最后仅给出16批去重后的总金额和批次数。", config)
    assert state.finished and "136" in state.messages[-1]["content"] and "16" in state.messages[-1]["content"]
    assert sum(requests) == 1
    print("steps", state.step, "hint", requests.index(True) + 1, "stop", state.stop_reason)
