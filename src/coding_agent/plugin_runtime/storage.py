"""插件状态。轮次和会话随异步调用链绑定，复用插件实例时不捕获旧会话。"""

from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import json
from pathlib import Path
import stat

from ..core.disk import run_disk, staged_write
from .types import PluginSource

_turn = ContextVar("plugin_turn", default=None)
_session = ContextVar("plugin_session", default=None)
_MISSING = object()
_LIMIT = 256 * 1024


@contextmanager
def session_state(root, session_id, memory=None):
    binding = [root, session_id, memory]
    token = _session.set(binding)
    try:
        yield
    finally:
        binding.clear()  # 子任务可能仍持有创建时的上下文。
        _session.reset(token)


@contextmanager
def turn_state(config, extensions, activate):
    binding = [config, extensions, {}] if activate else None
    token = _turn.set(binding)
    try:
        yield
    finally:
        current = _turn.get()
        if current:
            current.clear()
        _turn.reset(token)


def end_turn_state():
    """一次用户输入可能触发多次模型轮次，turn_end 观察者仍可读取本轮值。"""
    binding = _turn.get()
    if binding:
        # 旧任务保留自己的 ContextVar 副本。撤销原绑定，只给当前调用链新绑定。
        config, extensions, _ = binding
        binding.clear()
        _turn.set([config, extensions, {}])


def _digest(*parts):
    return sha256(json.dumps(parts, ensure_ascii=True).encode()).hexdigest()


def _encode(value):
    try:
        data = json.dumps(value, allow_nan=False, ensure_ascii=True).encode()
    except (TypeError, ValueError, RecursionError):
        raise ValueError("插件状态必须是有效 JSON 值") from None
    if len(data) > _LIMIT:
        raise ValueError("插件状态单值超过 256 KiB")
    return data


def _file(path, operation, data):
    if path.resolve() != path:
        raise ValueError("插件存储路径不允许链接")
    try:
        info = path.lstat()
    except FileNotFoundError:
        if operation != "set":
            return _MISSING
    else:
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("插件状态必须为独立普通文件")
    if operation == "set":
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with staged_write(path, data) as temporary:
            temporary.replace(path)
    elif operation == "delete":
        path.unlink(missing_ok=True)
    else:
        with path.open("rb") as stream:
            result = stream.read(_LIMIT + 1)
        if len(result) > _LIMIT:
            raise ValueError("插件状态单值超过 256 KiB")
        return result


class PluginStorage:
    """异步 get/set/delete，作用域为 global、project、session 或 turn。"""

    def __init__(self, runtime):
        self._runtime = runtime

    async def get(self, scope, key, default=None):
        data = await run_disk(self._access, scope, key, "get", None)
        if data is _MISSING:
            return default
        try:
            return json.loads(data)
        except (ValueError, RecursionError):
            raise ValueError("插件状态文件损坏") from None

    async def set(self, scope, key, value):
        await run_disk(self._access, scope, key, "set", _encode(value))

    async def delete(self, scope, key):
        await run_disk(self._access, scope, key, "delete", None)

    def _access(self, scope, key, operation, data):
        from .trust import plugin_current

        if scope not in ("global", "project", "session", "turn") or not isinstance(key, str) or not key:
            raise ValueError("无效的插件状态作用域或键")
        binding = _turn.get()
        runtime = self._runtime
        if not binding or not runtime.active:
            raise PermissionError("插件状态需要有效执行轮次")
        config, group, transient = binding
        config.check_workspace_binding()
        if not any(r is runtime for r in group._runtimes()) or not plugin_current(runtime, config, runtime.root):
            raise PermissionError("插件状态授权已失效")
        descriptor = runtime.descriptor
        project = str(config._bound_root)
        # 两个项目的同名本地插件不共享用户级数据。
        origin = project if descriptor.source is PluginSource.PROJECT else descriptor.source.value
        return _access_value(descriptor.id, origin, project, transient, scope, key, operation, data)


def builtin_value(config, plugin_id, scope, key, *, value=_MISSING, default=None):
    """由已绑定的内置工具和命令在磁盘线程调用，共用会话与临时存储。"""
    from ..builtin.policy import selected
    config.check_workspace_binding()
    if not selected(config, plugin_id) or scope not in ("session", "project"):
        raise PermissionError("内置插件状态不可用")
    write = value is not _MISSING
    data = _access_value(plugin_id, "builtin", str(config._bound_root), None, scope, key,
                         "set" if write else "get", _encode(value) if write else None)
    if write or data is _MISSING:
        return default
    return json.loads(data)


def _access_value(plugin_id, origin, project, transient, scope, key, operation, data):
    memory = transient if scope == "turn" else None
    identity = [origin, scope]
    if scope in ("project", "session"):
        identity.append(project)
    if scope == "session":
        session = _session.get()
        if not session:
            raise PermissionError("当前未绑定会话")
        root, session_id, memory = session
        identity.extend((str(root), session_id))
    name = _digest(plugin_id, *identity, key)
    if memory is not None:
        if operation == "get":
            return memory.get(name, _MISSING)
        if operation == "set":
            memory[name] = data
        else:
            memory.pop(name, None)
        return None
    directory = Path.home().resolve() / ".coding-agent" / "storage" / plugin_id
    return _file(directory / (name + ".json"), operation, data)
