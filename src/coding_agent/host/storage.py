"""插件状态。轮次和会话随异步调用链绑定，复用插件实例时不捕获旧会话。"""

from contextlib import contextmanager, ExitStack
from contextvars import ContextVar
from hashlib import sha256
import json
from pathlib import Path
import stat
from time import sleep

from coding_agent.host.disk import exclusive_file_lock, run_disk, staged_write
from coding_agent.host.session.session_scope import current_session, session_state as session_state
from coding_agent.plugin_runtime.types import PluginSource

_turn = ContextVar("plugin_turn", default=None)
_MISSING = object()
_LIMIT = 256 * 1024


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


def _plain_file(path):
    if path.resolve() != path:
        raise ValueError("插件存储路径不允许链接")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("插件状态必须为独立普通文件")
    return True


def _file(path, operation, data):
    if not _plain_file(path) and operation != "set":
        return _MISSING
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
        from coding_agent.host.trust import plugin_current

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
    from coding_agent.host.policy import selected
    config.check_workspace_binding()
    if not selected(config, plugin_id) or scope not in ("session", "project"):
        raise PermissionError("内置插件状态不可用")
    write = value is not _MISSING
    data = _access_value(plugin_id, "builtin", str(config._bound_root), None, scope, key,
                         "set" if write else "get", _encode(value) if write else None)
    if write or data is _MISSING:
        return default
    return json.loads(data)


def _storage_path(plugin_id, name):
    directory = Path.home().resolve() / ".coding-agent" / "storage" / plugin_id
    return directory / (name + ".json")


def _unique_fields(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("插件状态含重复字段")
    return value


def builtin_project(config, plugin_id, key, *, default, update=None, verify=None):
    """内置项目键的严格读取或持锁读改写。只读不建目录。回调在磁盘线程内执行。"""
    from coding_agent.host.policy import selected

    def current_path():
        config.check_workspace_binding()
        if not selected(config, plugin_id):
            raise PermissionError("内置插件状态不可用")
        name = _digest(plugin_id, "builtin", "project", str(config._bound_root), key)
        return _storage_path(plugin_id, name)

    if update is not None and verify is None:
        raise ValueError("项目状态更新缺少提交检查")
    path = current_path()
    with ExitStack() as stack:
        if update is not None:
            lock = path.with_suffix(".lock")
            _plain_file(lock)
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            # 短暂争用后重新读版本。持续占用时放弃，绝不移除别的进程的锁。
            for attempt in range(21):
                try:
                    stack.enter_context(exclusive_file_lock(lock, "项目记录正在更新"))
                    break
                except RuntimeError:
                    if attempt == 20:
                        raise
                    sleep(0.01)
            if current_path() != path:
                raise PermissionError("项目存储已变化")
            verify(None)
        raw = _file(path, "get", None)
        value = default if raw is _MISSING else json.loads(raw, object_pairs_hook=_unique_fields)
        if update is None:
            return value
        updated = update(value)
        with staged_write(path, _encode(updated)) as temporary:
            if current_path() != path or _file(path, "get", None) != raw:
                raise ValueError("项目存储已变化")
            verify(updated)
            temporary.replace(path)
        return updated


def _access_value(plugin_id, origin, project, transient, scope, key, operation, data):
    memory = transient if scope == "turn" else None
    identity = [origin, scope]
    if scope in ("project", "session"):
        identity.append(project)
    if scope == "session":
        root, session_id, memory = current_session()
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
    return _file(_storage_path(plugin_id, name), operation, data)


_access = ContextVar("session_key_access", default=None)


@contextmanager
def tool_access(config, name, allowed):
    """Revoke inherited task contexts when one authorised execution returns."""
    binding = [config, name, allowed]
    token = _access.set(binding)
    try:
        yield
    finally:
        binding.clear()
        _access.reset(token)


def session_operation(config, owner, key, *, read_only=False):
    """An opaque operation bound to one owner and one key. Commands can only read."""
    from coding_agent.host.catalog import TOOL_GROUPS
    from coding_agent.host.session.session_scope import claim_active

    def access(*, default=None, value=_MISSING):
        if read_only:
            if value is not _MISSING or not active():
                raise PermissionError("无权修改会话状态")
        else:
            binding = _access.get()
            if (not binding or binding[0] is not config or TOOL_GROUPS.get(binding[1]) != owner
                    or not binding[2]()):
                raise PermissionError("工具未获当前轮次授权")
        return builtin_value(config, owner, "session", key, value=value, default=default)

    active = claim_active() if read_only else None
    return access
