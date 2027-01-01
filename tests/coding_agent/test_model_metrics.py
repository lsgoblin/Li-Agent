"""本地 HTTP 故障边界与存储检查；真实成功模型另作 live 验收。"""

import json
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from agent_ai.openai_compatible import parse_usage
from coding_agent.host.runtime import run_task, resume_task, switch_model, session_config
from coding_agent.host.config import Config
from coding_agent.plugins.session.memory.store import MemorySessionStore
from coding_agent.host.session.store import SessionStore
from coding_agent.host.metrics import usage_totals
from coding_agent.plugins.entry.terminal import check_open, new_prompt
from coding_agent.host.console.status import ChatStatus, metrics_text
from prompt_toolkit.utils import get_cwidth


@pytest.fixture
def denied_endpoint():
    requests = []
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            self.send_response(403)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"denied","type":"permission_error"}}')
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/v1', requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


async def test_http403_switch_preserves_budget_history_and_requests(tmp_path, denied_endpoint, monkeypatch):
    monkeypatch.setenv('NO_PROXY', '127.0.0.1')
    url, requests = denied_endpoint
    config = Config(api_key='local-test', base_url=url, model='primary', fallback_models=('backup',),
                    workspace=str(tmp_path), session_dir=str(tmp_path/'sessions'), max_steps=2, use_summary=False)
    store = SessionStore(config.session_dir)
    events = []
    first = await run_task('Read existing files if needed.', config, store=store, on_event=events.append)
    assert first.stop_reason == 'model_error:PermissionDeniedError' and first.step == 1
    assert any(e.data.get('http_status') == 403 for e in events)
    sid = first.session_id
    check_open(store, sid)
    await switch_model(sid, 'backup', config, store=store)
    assert store.load(sid) == first
    assert session_config(config, store, sid).model == 'backup'
    second = await resume_task(sid, replace(config, max_steps=100), store=store, on_event=events.append)
    assert [e.data['model'] for e in events if e.kind == 'run_start'] == ['primary', 'backup']
    assert second.step == 2 and second.turn_start_step == 0
    assert second.messages == first.messages and second.tokens_in == first.tokens_in
    third = await resume_task(sid, config, store=store)
    assert third.stop_reason == 'max_steps' and third.step == 2
    assert [r['model'] for r in requests] == ['primary', 'backup']
    assert [m['outcome'] for m in store.metrics(sid)] == ['http_403', 'http_403']
    executions = store.diagnostics(sid)['execution_metrics']
    assert [(e['start_step'], e['end_step']) for e in executions] == [(0, 1), (1, 2), (2, 2)]
    assert all(e['elapsed'] >= 0 and e['tokens_out'] == 0 for e in executions)
    assert usage_totals(store.metrics(sid))['cache_read_tokens'] is None
    with pytest.raises(ValueError, match='未配置'):
        await switch_model(sid, 'unconfigured', config, store=store)
    assert SessionStore(config.session_dir).selected_model(sid) == 'backup'


@pytest.mark.parametrize('reason', ['requires_approval', 'no_progress', 'interrupted_tools'])
async def test_switch_does_not_bypass_protected_state(tmp_path, reason):
    store = MemorySessionStore()
    sid = store.new_session('task', workspace=tmp_path)
    state = store.load(sid)
    state.stop_reason = reason
    store.append_step(sid, state)
    config = Config(base_url="http://127.0.0.1:1", api_key='unused', model='a', fallback_models=('b',))
    with pytest.raises(ValueError, match='禁止切换'):
        await switch_model(sid, 'b', config, store=store)
    assert store.selected_model(sid) is None and store.load(sid) == state


def raw_usage(**extra):
    values = {'prompt_tokens':100, 'completion_tokens':10, **extra}
    return SimpleNamespace(**values, model_dump=lambda: values)


def test_usage_cache_semantics():
    u = parse_usage(raw_usage(prompt_tokens_details={'cached_tokens':70, 'cache_write_tokens':5}))
    assert (u.prompt_tokens, u.uncached_tokens, u.cache_read_tokens, u.cache_write_tokens) == (100, 25, 70, 5)
    assert u.prompt_tokens + u.completion_tokens == 110
    assert parse_usage(raw_usage()).cache_read_tokens is None
    assert parse_usage(raw_usage(prompt_cache_hit_tokens=0)).cache_read_tokens == 0
    assert parse_usage(raw_usage(prompt_cache_hit_tokens=70)).cache_write_tokens is None
    assert parse_usage(raw_usage(prompt_tokens_details={'cached_tokens':101})).cache_read_tokens is None


@pytest.mark.parametrize('store_type', [SessionStore, MemorySessionStore])
def test_metrics_roundtrip_and_fork(tmp_path, store_type):
    store = store_type(tmp_path/'sessions')
    sid = store.new_session('task', workspace=tmp_path)
    assert store.metrics(sid) == [] and '↑?' in metrics_text([])
    item = {'model':'a', 'purpose':'main', 'elapsed':0.5, 'outcome':'stop',
            'usage':{'prompt_tokens':100, 'completion_tokens':10, 'cache_read_tokens':70, 'cache_write_tokens':0}}
    store.record_metrics(sid, item)
    state = store.load(sid)
    state.step = 1
    state.messages.append({'role':'assistant','content':'OK'})
    state.finished, state.stop_reason = True, 'done'
    store.append_step(sid, state)
    store.select_model(sid, 'b')
    exported = tmp_path/'export.jsonl'
    store.export(sid, exported, secrets=())
    imported = store.import_session(exported, secrets=())
    forked = store.fork(sid)
    for current in (sid, imported, forked):
        assert store.metrics(current) == [item]
        assert store.selected_model(current) == 'b'
        assert '70.0%' in metrics_text(store.metrics(current))
        assert '总量 110' in metrics_text(store.metrics(current))
    unknown = {**item, 'usage':None, 'outcome':'cancelled'}
    store.record_metrics(sid, unknown)
    assert usage_totals(store.metrics(sid))['prompt_tokens'] is None
    assert '最近CH ?' in metrics_text(store.metrics(sid))
    with pytest.raises(ValueError):
        store.record_metrics(sid, {**item,'elapsed':float('nan')})


async def test_toolbar_chinese_multiline_narrow_input():
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        prompt = new_prompt()
        status = ChatStatus(Config(base_url="http://127.0.0.1:1", api_key='unused', model='测试模型', workspace='D:/中文目录'))
        prompt.bottom_toolbar = lambda: status.text(30)
        assert all(get_cwidth(line) <= 30 for line in status.text(30).splitlines())
        pipe.send_text('中文\n第二行\r')
        assert await prompt.prompt_async() == '中文\n第二行'
