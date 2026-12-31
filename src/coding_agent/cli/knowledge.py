"""两种 Chat 共用的显式本地知识库操作。命令和问答不进入会话消息。"""

import asyncio
from collections import Counter
from contextlib import aclosing, nullcontext
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from secrets import token_hex
from time import monotonic
from urllib.parse import urlsplit

from agent_ai.types import StreamResponse
from agent_core.state import AgentState, PROTECTED_STOPS

from .. import app
from ..builtin.policy import KNOWLEDGE_ID, selected
from ..config import valid_provider_url
from ..core.disk import run_disk
from ..core.export import redact, safe_text
from ..core.metrics import measured_stream
from ..core.security import Security
from ..features.knowledge import messages, render_answer, search
from ..harness.knowledge_sources import Sources, credentials, relative, sensitive
from ..harness.knowledge_store import KnowledgeError, KnowledgeStore
from ..harness.preset import apply_preset
from ..plugin_runtime.permissions import permits


USAGE = """项目知识库 · 默认无来源，仅支持项目内 UTF-8 的 .md、.txt
/knowledge preview 相对路径   预览一个文件或目录，不读取正文
/knowledge index 确认码       仅授权清单中的文件在本地建库
/knowledge list              查看已授权的文件
/knowledge refresh           只刷新已授权的文件
/knowledge remove 相对路径    撤销文件或目录的本地授权
/knowledge clear             预览整库删除，不删除源文件
/knowledge search 关键词      仅在本地查找原文和行号
/knowledge ask 问题           本地预览将发给当前模型的片段
/knowledge send 确认码        仅发送本次问题和已预览的片段一次
/knowledge cancel            取消待确认操作
确认码有效期 5 分钟。其他操作会取消旧确认。临时 Chat 仅在内存建库。"""


@dataclass(frozen=True)
class Pending:
    action: str
    code: str
    expires: float
    scope: tuple
    version: object
    data: object

    def check(self, scope, version):
        if self.scope != scope or self.version != version or monotonic() >= self.expires:
            raise KnowledgeError("确认已失效，请重新预览。")


def _bind(config, store, session_id, temporary, *, revoking=False):
    config.check_workspace_binding()
    if session_id:
        snapshot = store.snapshot(session_id)
        header, agent = snapshot.header, snapshot.load()
        if (header.get("delegated_from") or header.get("workspace") != str(config._bound_workspace)
                or agent.stop_reason in PROTECTED_STOPS):
            raise KnowledgeError("当前会话不能使用此项目知识库。")
        bound = app._session_config(config, header)
    else:
        header, agent = {}, AgentState()
        bound = apply_preset(config)
    if not selected(bound, KNOWLEDGE_ID):
        raise KnowledgeError(f"{KNOWLEDGE_ID} 未启用")
    if bound._delegated_from or (not revoking and not permits(bound, "read")):
        raise KnowledgeError("当前会话未获准读取项目文件。")
    scope = (bound._bound_workspace, bound._workspace_identity, Path.home().resolve(),
             store.root, id(store), session_id, temporary, bound.preset_digest, bound.effective_permissions,
             bound.allowed_tools, bound.model, bound.endpoint_id, bound.input_token_budget,
             bound.reasoning_effort, bound.max_output_tokens, bound.max_model_requests,
             bound.max_active_seconds, bound.max_parallel_calls, bound.security_audit)
    return bound, scope, header, agent


def _report(counts):
    return "，".join(f"{reason} {n}" for reason, n in counts.items() if n)


def _retrieve(config, store, base, question, *, asking):
    if not question or len(question) > 512 or not question.isprintable():
        raise KnowledgeError("请输入 1 至 512 个可见字符。")
    sources = Sources(config, store)
    if sensitive(question, sources.keys):
        raise KnowledgeError("问题疑似包含凭据，已拒绝。")
    skipped = Counter()
    hits = search(base.docs.values(), question, read=sources.current, discarded=skipped)
    sources.check()
    if asking and hits:
        policy = app._context_policy(config)
        while hits and policy.estimate(messages(question, hits), []) > policy.input_token_budget:
            hits.pop()
            skipped["模型输入预算不足"] += 1
    # 扫描后续文档时，先命中的来源或用户凭据可能已经变化。
    final = Sources(config, store)
    if sensitive(question, final.keys):
        raise KnowledgeError("问题疑似包含凭据，已拒绝。")
    for path in dict.fromkeys(h.path for h in hits):
        if final.current(base.docs[path]) is None:
            raise KnowledgeError("来源已变化，请刷新后重新检索。")
    final.check()
    return hits, skipped


def _local(command, arg, pending, config, store, session_id, temporary, state, owner):
    revoking = command in ("remove", "clear")
    bound, scope, _, _ = _bind(config, store, session_id, temporary, revoking=revoking)
    db = KnowledgeStore(bound, temporary, state)

    def check():
        current = _bind(config, store, session_id, temporary, revoking=revoking)[1]
        if scope != current or (pending and monotonic() >= pending.expires):
            raise KnowledgeError("授权或会话已变化，请重新操作。")
        if owner.cancelling():
            raise asyncio.CancelledError

    def preview(action, version, data, description):
        code = token_hex(4)
        return (f"{description}\n确认请执行 /knowledge {action} {code}",
                Pending(action, code, monotonic() + 300, scope, version, data))

    stamp = db.stamp()
    if command == "clear":
        if arg:
            pending.check(scope, stamp)
            db.clear(stamp, check)
            return "已清除本项目索引和来源授权，源文件保持不变。", None
        if not stamp:
            return "当前没有知识库。", None
        return preview("clear", stamp, None, "将移除本项目全部索引和来源授权，保留源文件。")

    base = db.load()
    if pending:
        pending.check(scope, base.version)
    if command == "list" and not arg:
        return "\n".join(sorted(base.docs)) or "尚无授权来源，使用 /knowledge preview 相对路径。", None
    if command == "preview" and arg:
        sources = Sources(bound, store)
        selection = sources.preview(arg)
        skipped = _report(sources.skips)
        if not selection:
            return f"没有可收录文件。{skipped}", None
        lines = [f"本地收录清单（{len(selection)} 个文件），不发送给模型。", *selection]
        if skipped:
            lines.append("跳过  " + skipped)
        return preview("index", base.version, selection, "\n".join(lines))
    if command == "remove" and arg:
        path = relative(arg)
        docs = {p: d for p, d in base.docs.items() if p != path and not p.startswith(path + "/")}
        if len(docs) == len(base.docs):
            raise KnowledgeError("未找到已授权的来源。")
        db.publish(base, docs, check)
        return f"已撤销 {len(base.docs) - len(docs)} 个来源。", None
    if command == "index" or (command == "refresh" and not arg):
        sources = Sources(bound, store)
        docs, counts = sources.update(base, pending.data if pending else None)
        if docs != base.docs:
            db.publish(base, docs, check)
        return "\n".join(filter(None, (f"本地索引共 {len(docs)} 个文件。", _report(counts),
                                      "跳过  " + _report(sources.skips) if sources.skips else ""))), None
    if command in ("search", "ask"):
        asking = command == "ask"
        hits, skipped = _retrieve(bound, store, base, arg, asking=asking)
        if stamp != db.stamp():
            raise KnowledgeError("知识库已变化，请重新检索。")
        check()
        lines = [f"采用 {len(hits)} 个片段。" if hits else "未找到可用依据，未发送请求。"]
        if skipped:
            lines.append("舍弃  " + _report(skipped))
        lines.extend(f"{h.id}  {h.location}  {json.dumps(h.text, ensure_ascii=False)}" for h in hits)
        if not asking or not hits:
            return "\n".join(lines), None
        if not valid_provider_url(bound.base_url):
            raise KnowledgeError("模型地址不符合发送要求。")
        if not session_id and Security(store, session_id, bound).enabled:
            raise KnowledgeError("启用了会话预算或审计，请先打开会话。")
        lines.insert(0, f"仅本地预览，尚未发送。目标 {bound.model}（{urlsplit(bound.base_url).netloc}）")
        lines.insert(1, f"问题  {arg}")
        lines.append("确认后仅发送问题和上述不可信片段，不发送路径或会话历史。")
        return preview("send", base.version, (arg, _fingerprint(hits)), "\n".join(lines))
    raise KnowledgeError("用法有误，请输入 /knowledge 查看说明。")


def _fingerprint(hits):
    return sha256(repr(hits).encode()).digest()


async def _send(pending, config, store, session_id, temporary, state):
    question, expected = pending.data
    bound, scope, header, agent = await run_disk(_bind, config, store, session_id, temporary)
    pending.check(scope, pending.version)
    db = KnowledgeStore(bound, temporary, state)

    def verified():
        current, current_scope, _, _ = _bind(config, store, session_id, temporary)
        stamp = db.stamp()
        base = db.load()
        pending.check(current_scope, base.version)
        hits, _ = _retrieve(current, store, base, question, asking=True)
        if not hits or _fingerprint(hits) != expected or db.stamp() != stamp:
            raise KnowledgeError("依据已失效，请刷新后重新提问。")
        pending.check(_bind(config, store, session_id, temporary)[1], base.version)
        return hits

    sent = await run_disk(verified)
    request = messages(question, sent)

    async def checked(view, tools):
        # 额度预留与插件决策可能等待。紧邻模型适配器再次核对授权和实际输入。
        if await run_disk(verified) != sent or view != messages(question, sent) or tools:
            raise KnowledgeError("发送内容已变化，请重新提问。")
        async with aclosing(app._configured_stream(bound, caps.services)(view, [])) as stream:
            async for event in stream:
                yield event

    async def unmetered():
        security = Security(store, session_id, bound)
        if security.enabled:
            raise KnowledgeError("启用了会话预算或审计，请先打开会话。")
        async with security.guard("model", "main"), aclosing(checked(request, [])) as stream:
            async for event in stream:
                yield event

    reply = StreamResponse(summary=True)
    async with app._model_turn(bound, agent, header, None, False) as (caps, plugins):
        if not await plugins.allow("before_model_request", purpose="main"):
            raise KnowledgeError("宿主或插件拒绝发送。")
        response = (measured_stream(checked, request, [], store=store, session_id=session_id,
                                    config=bound, purpose="main") if session_id else unmetered())
        size = 0
        async with asyncio.timeout(90), aclosing(response):
            async for event in response:
                size += len(event.text)
                if size > 65536 or not reply.accept(event):
                    raise KnowledgeError("模型响应无效，已隐藏。")
        if reply.error():
            raise KnowledgeError("模型未返回完整回答。")
        await plugins.emit("after_model_response", purpose="main")
    if await run_disk(verified) != sent:
        raise KnowledgeError("来源已失效，已隐藏回答。")
    try:
        return render_answer("".join(reply.text), sent)
    except ValueError:
        raise KnowledgeError("回答或引用无法核对，已隐藏。") from None


async def manage(raw_arg: str, *, config, store, session_id, temporary: bool, state: dict) -> str:
    if config is not None and not selected(config, KNOWLEDGE_ID):
        state.pop("pending", None)
        raise ValueError(f"{KNOWLEDGE_ID} 未启用")
    if not raw_arg.strip():
        return USAGE
    command, *rest = raw_arg.strip().split(maxsplit=1)
    arg = rest[0] if rest else ""
    pending = state.pop("pending", None)
    if command == "cancel" and not arg:
        return "已取消待确认操作。"
    if command in ("index", "send") or (command == "clear" and arg):
        if not isinstance(pending, Pending) or pending.action != command or pending.code != arg:
            raise ValueError("确认码无效，请重新预览。")
    else:
        pending = None
    try:
        with store.claim(session_id) if session_id else nullcontext():
            if command == "send":
                result = await _send(pending, config, store, session_id, temporary, state)
            else:
                result, candidate = await run_disk(_local, command, arg, pending, config, store, session_id,
                                                   temporary, state, asyncio.current_task())
                if candidate:
                    state["pending"] = candidate
            return safe_text(redact(result, await run_disk(credentials, config)))
    except KnowledgeError as exc:
        raise ValueError(str(exc)) from None
    except PermissionError:
        raise ValueError("权限或调用预算不足，操作已停止。") from None
    except TimeoutError:
        raise ValueError("操作超时，请重新核对。") from None
    except Exception:
        # 不透传项目路径、数据库异常、端点、请求正文或供应商错误。
        raise ValueError("知识库操作失败，请检查会话、授权和模型配置。") from None
