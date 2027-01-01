"""Value types shared by the host and trusted service plugins. No implementation imports."""

from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class ModelTarget:
    """Only the selected endpoint is available to an adapter."""

    protocol: str
    api_key: str = field(repr=False)
    base_url: str
    model: str
    scope: str
    effort: str | None
    max_tokens: int | None

    @classmethod
    def from_config(cls, config):
        return cls(config.protocol, config.api_key, config.base_url, config.wire_model,
                   config.endpoint_id + "/" + config.wire_model, config.reasoning_effort,
                   config.max_output_tokens)


@dataclass(frozen=True, slots=True)
class ModelAdapter:
    bind: Callable
    validate_history: Callable
    catalog: Callable | None = None
    efforts: Callable | None = None

    def __post_init__(self):
        if (not callable(self.bind) or not callable(self.validate_history)
                or any(c is not None and not callable(c) for c in (self.catalog, self.efforts))):
            raise ValueError("模型适配器接口无效")


@dataclass(frozen=True, slots=True)
class ContextProvider:
    policy: Callable
    create: Callable
    view: Callable
    compact: Callable
    summarize_branch: Callable = lambda summarize: summarize
