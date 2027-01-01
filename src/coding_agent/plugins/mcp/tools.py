"""Adapt discovered MCP declarations to approval proposals without dispatching calls."""

from hashlib import sha256
import json

from agent_core.tools import Tool, ToolResult
from coding_agent.host.session.export import redact
from coding_agent.host.web_output import Output, clean, render


def digest(data):
    return sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _content(response, secrets):
    chunks = [block.text for block in response.content if block.type == "text"]
    data = response.structured_content
    if data is not None:
        # Many servers also serialize structuredContent into a single text block.
        if len(chunks) == 1 and data == {"result": chunks[0]}:
            # The Python SDK wraps a string return value in a result field.
            data = None
        elif len(chunks) == 1:
            try:
                if json.loads(chunks[0]) == data:
                    chunks.clear()
            except (ValueError, RecursionError):
                pass
        if data is not None:
            chunks.append(json.dumps(redact(data, secrets), ensure_ascii=False))
    if any(block.type != "text" for block in response.content):
        chunks.append("[已省略非文本内容]")
    return redact("\n".join(chunks), secrets)


def render_response(response, secrets, name, limit):
    result = render(Output(_content(response, secrets), name), limit)
    result.ok = not response.is_error
    return result


def create_mcp_tool(item, make_validator, *, config, server, available, calls, target):
    name = server.alias(item.name)
    secrets = (config.api_key, *(provider.key for provider in config.providers.values()))
    schema = item.input_schema
    if (schema.get("type") != "object" or not isinstance(schema.get("properties", {}), dict)
            or "on_update" in schema.get("properties", {}) or len(json.dumps(schema)) > 16384
            or redact(schema, secrets) != schema):
        raise ValueError("不支持的参数声明")
    schema = {**schema, "properties": schema.get("properties", {}), "additionalProperties": False}
    validator = make_validator(schema)
    description = clean(redact(item.description or item.name, secrets))[:512]

    async def execute(**arguments):
        if not await available():
            return ToolResult(False, "MCP 服务已停止或授权已失效。")
        try:
            json.dumps(arguments, allow_nan=False)
            if arguments.keys() - schema["properties"].keys() or not validator.is_valid(arguments):
                return ToolResult(False, "MCP 参数与工具声明不符。")
        except Exception:
            return ToolResult(False, "MCP 参数无法校验。")
        if calls() >= server.max_calls:
            return ToolResult(False, "本轮 MCP 服务调用额度已用尽。")
        if config.approval_policy != "ask":
            return ToolResult(False, "当前策略禁止需要逐次审批的 MCP 调用。")
        binding = target(name, arguments)
        return ToolResult(False, "MCP 调用需要人工审批，尚未执行。",
                          {"requires_approval": True, "approval_contract": 4,
                           "approval_permissions": config.effective_permissions,
                           "approval_binding": binding + ":" + digest([schema, item.description])})

    return Tool(name, f"External MCP tool ({server.name}): {description}", schema, execute)
