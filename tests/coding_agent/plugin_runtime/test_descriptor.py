"""HAR-02 静态描述与宿主提供的注册入口。"""

import json
from dataclasses import FrozenInstanceError

import pytest

from coding_agent.plugin_runtime import (
    API_VERSION, PluginContext, PluginDescriptor, PluginSource, parse_descriptors, register_plugins,
)


def metadata(plugin_id="acme.demo", **overrides):
    return {"id": plugin_id, "version": "1.2.3", "api_version": 1, **overrides}


def test_builtin_and_local_static_metadata(tmp_path, monkeypatch):
    marker = tmp_path / "imported"
    (tmp_path / "demo.py").write_text(f"from pathlib import Path\nPath({str(marker)!r}).touch()\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    manifest = tmp_path / "demo.json"
    manifest.write_text(json.dumps(metadata("demo", author="Li", description="本地示例",
                                            config_keys=["maxItems"], capabilities=["tools.read", "events"])))
    builtin, local = parse_descriptors([
        (PluginSource.BUILTIN, metadata("builtin.filesystem", version="0.1.0", config_keys=["maxItems"],
                                        author="Li-Agent", description="文件", capabilities=["tools.read"])),
        (PluginSource.PROJECT, json.loads(manifest.read_text())),
    ])
    assert not marker.exists()
    assert (builtin.source, builtin.version, builtin.api_version) == (PluginSource.BUILTIN, "0.1.0", API_VERSION)
    assert (local.source, local.version, local.api_version) == (PluginSource.PROJECT, "1.2.3", 1)
    assert builtin.config_bindings == (("builtin.filesystem", "maxItems"),)
    assert local.config_bindings == (("demo", "maxItems"),)
    assert (local.author, local.description, local.capabilities) == ("Li", "本地示例", ("tools.read", "events"))
    seen = []

    def register(ctx):
        assert isinstance(ctx, PluginContext)
        seen.append(ctx.descriptor)
        with pytest.raises(FrozenInstanceError):
            ctx.descriptor = builtin

    register_plugins([(builtin, register), (local, register)])
    assert seen == [builtin, local]
    assert not marker.exists()


@pytest.mark.parametrize("source", list(PluginSource))
def test_host_binds_source_and_freezes_declarations(source):
    keys, capabilities = ["timeout"], ["events"]
    plugin_id = "builtin.usage_monitor" if source is PluginSource.BUILTIN else "my-plugin"
    [descriptor] = parse_descriptors([(source, metadata(plugin_id, config_keys=keys, capabilities=capabilities))])
    keys.clear()
    capabilities.clear()
    assert descriptor.source is source
    assert descriptor.config_bindings == ((plugin_id, "timeout"),)
    assert descriptor.capabilities == ("events",)
    with pytest.raises(FrozenInstanceError):
        descriptor.source = PluginSource.BUILTIN


@pytest.mark.parametrize("bad", [
    {"id": ""}, {"id": "a..b"}, {"id": "A.B"}, {"id": "../demo"}, {"id": "x/y"},
    {"id": " demo"}, {"id": "x" * 129}, {"id": "core"}, {"id": "host.events"},
    {"id": "builtin"}, {"id": "builtin.filesystem"}, {"id": "li-agent.tools"},
    {"id": "coding_agent"}, {"id": "existing"}, {"source": "builtin"}, {"trusted": True},
    {"api_version": 2}, {"api_version": True}, {"api_version": 1.0}, {"api_version": "1"},
    {"version": ""}, {"version": "1/2"}, {"version": 1}, {"author": None}, {"description": []},
    {"config_keys": ["other.key"]}, {"config_keys": ["a", "a"]}, {"config_keys": "timeout"},
    {"capabilities": ["tools..read"]}, {"capabilities": ["read", "read"]}, {"capabilities": [1]},
])
def test_bad_manifest_rejects_entire_batch_before_execution(tmp_path, bad):
    marker = tmp_path / "registered"

    def register(ctx):
        marker.touch()

    with pytest.raises(ValueError):
        descriptors = parse_descriptors([
            (PluginSource.USER, metadata("existing")),
            (PluginSource.PACKAGE, {**metadata(), **bad}),
        ])
        register_plugins((descriptor, register) for descriptor in descriptors)
    assert not marker.exists()


@pytest.mark.parametrize("field", ["id", "version", "api_version"])
def test_missing_field(field):
    data = metadata()
    del data[field]
    with pytest.raises(ValueError, match="必填"):
        parse_descriptors([(PluginSource.PROJECT, data)])


def test_direct_descriptor_cannot_bypass_validation():
    with pytest.raises(ValueError, match="API"):
        PluginDescriptor(source=PluginSource.USER, **metadata(api_version=0))
    with pytest.raises(ValueError, match="来源"):
        PluginDescriptor(source="builtin", **metadata("builtin.demo"))
    with pytest.raises(ValueError, match="命名空间"):
        PluginDescriptor(source=PluginSource.BUILTIN, **metadata())


def test_duplicate_across_separate_batches_never_calls_first_entry(tmp_path):
    marker = tmp_path / "registered"

    def register(ctx):
        marker.touch()

    with pytest.raises(ValueError, match="重复插件 ID"):
        parse_descriptors([(PluginSource.PROJECT, metadata()), (PluginSource.USER, metadata(version="2.0"))])
    first = PluginDescriptor(source=PluginSource.PROJECT, **metadata())
    second = PluginDescriptor(source=PluginSource.USER, **metadata(version="2.0"))
    with pytest.raises(ValueError, match="重复插件 ID"):
        register_plugins([(first, register), (second, register)])
    assert not marker.exists()


def test_invalid_entry_preflight_and_return_contract(tmp_path):
    marker = tmp_path / "registered"
    first, second = parse_descriptors([(PluginSource.USER, metadata("one")), (PluginSource.USER, metadata("two"))])

    def register(ctx):
        marker.touch()

    async def asynchronous(ctx):
        marker.touch()

    class AsyncEntry:
        async def __call__(self, ctx):
            marker.touch()

    def generator(ctx):
        yield ctx

    for bad in (None, PluginContext, lambda: None, lambda ctx, required: None, asynchronous, AsyncEntry(), generator):
        with pytest.raises(TypeError, match="register"):
            register_plugins([(first, register), (second, bad)])
        assert not marker.exists()
    with pytest.raises(TypeError, match="None"):
        register_plugins([(first, lambda ctx: asynchronous(ctx))])
    assert not marker.exists()
