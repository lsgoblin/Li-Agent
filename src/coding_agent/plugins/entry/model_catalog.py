"""Chat-local discovery and effort choices. Never rewrite user settings."""

import asyncio
from dataclasses import replace

import httpx2

from agent_ai.catalog import list_models
from agent_ai.types import REASONING_EFFORTS
from coding_agent.host.config import ModelProfile, Provider, valid_provider_url
from coding_agent.host.services import model_adapter


class ChatModels:
    def __init__(self):
        self.catalogs = {}
        self.choices = {}
        self.probed = {}

    @staticmethod
    def _scope(name, provider):
        return name, provider.protocol, provider.url, provider.key

    @staticmethod
    def _legacy(config):
        return Provider("openai", config.base_url, config.api_key, config.model_profiles)

    async def refresh(self, config, *, startup=False):
        async def fetch(name, provider):
            label = name or "默认端点"
            try:
                async with asyncio.timeout(1.5 if startup else 5):
                    discover = model_adapter(config, provider.protocol).catalog
                    if discover is None:
                        return f"{label} 不支持远程发现，保留原目录"
                    models = await discover(list_models, provider)
            except (httpx2.HTTPError, TimeoutError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                return f"{label} 刷新失败，保留原目录"
            scope = self._scope(name, provider)
            known = self.catalogs.setdefault(scope, {})
            fresh = {k: v for k, v in models.items() if len(k) + len(name) <= 254
                     and (name or not k.startswith("@"))}
            if len(known.keys() | fresh.keys()) > 4096:
                return f"{label} 目录过大，保留原目录"
            known.update(fresh)
            return f"{label} 获取 {len(fresh)} 项"

        if config.execution_stopped():
            return "宿主已停用，未刷新模型目录。"
        providers = config.providers or {"": self._legacy(config)}
        results = await asyncio.gather(*(fetch(name, p) for name, p in providers.items()
                                         if p.key and not p.unavailable and valid_provider_url(p.url)
                                         and p.key.isascii() and p.key.isprintable()))
        return "；".join(results) or "没有可刷新的服务商。"

    def apply(self, config):
        if not config.providers:
            profiles = dict(config.model_profiles)
            scope = self._scope("", self._legacy(config))
            for name in self.catalogs.get(scope, {}):
                profiles.setdefault(name, ModelProfile())
            for name in dict.fromkeys((*config.model_catalog, *profiles)):
                key = (scope, name)
                if key in self.choices:
                    profiles[name] = replace(profiles.get(name, ModelProfile()), reasoning_effort=self.choices[key])
            return replace(config, model_profiles=profiles) if profiles != config.model_profiles else config
        providers = {}
        for name, provider in config.providers.items():
            scope = self._scope(name, provider)
            models = dict(provider.models)
            for model in self.catalogs.get(scope, {}):
                models.setdefault(model, ModelProfile())
            for model, profile in models.items():
                key = (scope, model)
                if key in self.choices:
                    models[model] = replace(profile, reasoning_effort=self.choices[key])
            providers[name] = replace(provider, models=models)
        return replace(config, providers=providers)

    def effort(self, config, args, *, refreshed=None):
        if len(args) > 1:
            raise ValueError("用法：/effort [档位、default 或 refresh]")
        profile = config.model_profiles.get(config.model, ModelProfile())
        levels = profile.reasoning_efforts
        provider = config.providers[config.provider_id] if config.providers else self._legacy(config)
        scope = self._scope(config.provider_id, provider)
        key = (scope, config.wire_model)
        if refreshed is not None:
            self.probed[key] = refreshed
        if key in self.probed:
            levels = tuple(x for x in self.probed[key] if levels is None or x in levels)
        elif levels is None:
            levels = self.catalogs.get(scope, {}).get(config.wire_model)
        if config.protocol not in ("openai", "responses"):
            levels = ()
        current = config.reasoning_effort
        if args:
            value = args[0]
            if value != "default" and (value not in REASONING_EFFORTS or levels is not None and value not in levels):
                raise ValueError("不支持该推理档位，原设置未变。")
            current = None if value == "default" else value
            self.choices[key] = current
        available = "未知，需向服务商确认" if levels is None else "、".join(levels) or "无可选档位"
        text = f"{config.model} · 推理级别：{current or '沿用端点默认'} · 可用档位：{available}"
        if levels is None:
            text += "。可用 /effort refresh 探测（可能计费）。"
        elif current and current not in levels:
            text += "。当前选择不在可用列表中，已保留原设置，请切换档位或用 /effort default。"
        return text
