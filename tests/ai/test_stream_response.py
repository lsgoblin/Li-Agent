from agent_ai.types import StreamEvent, StreamResponse, Usage


def test_usage_and_done_boundaries_depend_on_request_kind():
    first = StreamEvent("usage", usage=Usage(3, 1))
    second = StreamEvent("usage", usage=Usage(5, 2))
    for summary in (False, True):
        reply = StreamResponse(summary=summary)
        assert reply.accept(first)
        assert reply.accept(second) is not summary
        assert reply.usage is second.usage
        reply.accept(StreamEvent("done", finish_reason="stop"))
        assert reply.error() == ("invalid_response" if summary else "")
        assert not reply.accept(StreamEvent("text_delta", text="late"))
        assert reply.text == [] and reply.error() == "invalid_response"


def test_tool_calls_require_matching_finish_and_unique_ids():
    call = StreamEvent("tool_call", tool_call_id="a", tool_name="read", tool_args_raw="{}")
    for summary, count, reason, error in [
        (False, 1, "tool_calls", ""), (False, 2, "tool_calls", "invalid_response"),
        (False, 0, "tool_calls", "invalid_response"), (False, 1, "stop", "invalid_response"),
        (True, 1, "tool_calls", "invalid_response"), (True, 0, "tool_calls", "model_tool_calls"),
        (False, 1, "length", "model_length"),
    ]:
        reply = StreamResponse(summary=summary)
        for _ in range(count):
            reply.accept(call)
        reply.accept(StreamEvent("done", finish_reason=reason))
        assert reply.error() == error
