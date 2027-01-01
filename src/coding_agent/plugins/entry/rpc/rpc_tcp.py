"""本机回环上的独立 JSONL RPC 连接。"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from contextlib import asynccontextmanager
from functools import partial
from secrets import compare_digest

from coding_agent.host.config import Config
from coding_agent.host.session.export import redact

from coding_agent.host.console.json_events import _redact_data, encode_line
from .rpc import MAX_REQUEST, RpcServer, _OutputClosed, _unique_fields

HOST = "127.0.0.1"
AUTH_TIMEOUT = 5
MAX_CLIENTS = 32
MAX_BUFFERED_OUTPUT = 4 * 1024 * 1024


class _ClientProtocol(asyncio.StreamReaderProtocol):
    def __init__(self, connect) -> None:
        self.disconnected = asyncio.Event()
        reader = asyncio.StreamReader(limit=MAX_REQUEST - 1)
        super().__init__(reader, partial(connect, self.disconnected))

    def eof_received(self) -> bool:
        self.disconnected.set()
        return super().eof_received()

    def connection_lost(self, exc: Exception | None) -> None:
        self.disconnected.set()
        super().connection_lost(exc)


class _SocketWriter:
    def __init__(self, stream: asyncio.StreamWriter, token: str, api_key: str) -> None:
        self.stream = stream
        self.token = token
        self.secrets = (token, api_key, api_key.strip())

    def write(self, record: dict) -> None:
        if self.stream.is_closing():
            raise _OutputClosed()
        record = record.copy()
        if "id" in record:
            record["id"] = redact(record["id"], self.secrets)
        if "data" in record:
            record["data"] = _redact_data(record["data"], (self.token,))
        if "error" in record:
            record["error"] = redact(record["error"], self.secrets)
        data = (encode_line(record) + "\n").encode("utf-8")
        # 运行回调同步写事件。慢客户端超出缓冲上限时只结束该连接。
        if self.stream.transport.get_write_buffer_size() + len(data) > MAX_BUFFERED_OUTPUT:
            self.stream.transport.abort()
            raise _OutputClosed()
        try:
            self.stream.write(data)
        except OSError as exc:
            raise _OutputClosed() from exc


async def _serve_client(config: Config, token: str, reader: asyncio.StreamReader,
                        stream: asyncio.StreamWriter, disconnected: asyncio.Event) -> None:
    async def read_line() -> bytes:
        try:
            return await reader.readuntil(b"\n")
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError):
            return b""

    try:
        line = await asyncio.wait_for(read_line(), AUTH_TIMEOUT)
        if not line:
            return
        try:
            request = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_fields)
        except (ValueError, RecursionError):
            request = None
        supplied = None
        if isinstance(request, dict) and request.get("type") == "auth" and not request.keys() - {"type", "token", "id"}:
            supplied = request.get("token")
        if not isinstance(supplied, str) or not supplied.isascii():
            supplied = ""
        accepted = compare_digest(supplied, token)
        writer = _SocketWriter(stream, token, config.api_key)
        response = {"type": "response", "command": "auth", "success": accepted}
        if not accepted:
            response["error"] = "RPC 鉴权失败。"
        writer.write(response)
        if accepted:
            await RpcServer(config, transport_secrets=(token,)).serve(
                read_line=read_line, writer=writer, stop_event=disconnected)
    except (TimeoutError, _OutputClosed, ValueError, RecursionError):
        pass
    finally:
        stream.close()
        try:
            await asyncio.wait_for(stream.wait_closed(), AUTH_TIMEOUT)
        except (OSError, TimeoutError):
            stream.transport.abort()


@asynccontextmanager
async def listen_rpc(config: Config, port: int, token: str):
    if re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token) is None:
        raise ValueError("AGENT_RPC_TOKEN 必须是 32–128 个 URL 安全字符（字母、数字、_ 或 -）。")
    clients: dict[asyncio.Task, asyncio.StreamWriter] = {}
    closing = False

    def connect(disconnected: asyncio.Event, reader: asyncio.StreamReader,
                stream: asyncio.StreamWriter) -> None:
        if closing or len(clients) >= MAX_CLIENTS:
            stream.transport.abort()
            return
        task = asyncio.create_task(_serve_client(config, token, reader, stream, disconnected))
        clients[task] = stream
        task.add_done_callback(clients.pop)

    loop = asyncio.get_running_loop()
    server = await loop.create_server(lambda: _ClientProtocol(connect), HOST, port,
                                      reuse_address=False)
    try:
        yield server
    finally:
        closing = True
        server.close()
        active = list(clients.items())
        for _, stream in active:
            stream.transport.abort()
        await asyncio.gather(*(task for task, _ in active))
        await server.wait_closed()


async def run_rpc_tcp(config: Config, port: int, token: str) -> None:
    async with listen_rpc(config, port, token) as server:
        _, bound_port = server.sockets[0].getsockname()
        print(f"RPC listening on {HOST}:{bound_port}", file=sys.stderr, flush=True)
        # start_server 已开始监听；由 listen_rpc 先断开连接，再等待监听退出。
        await asyncio.Future()
