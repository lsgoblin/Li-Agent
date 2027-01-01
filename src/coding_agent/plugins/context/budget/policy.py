"""Estimate the selected model's input using the applicable observed prefix."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from agent_ai.tokenization import FLASH, FlashCounter
from coding_agent.host.images import image_count
from coding_agent.host.view import PromptSample, _flash_estimate, _prompt_digest, estimate_prompt_tokens


@dataclass(frozen=True)
class CompactPolicy:
    # 应用自设的估算输入阈值，不代表模型窗口大小。
    input_token_budget: int = 32_000
    sample: PromptSample | None = None
    model: str = ""
    endpoint_digest: bytes = b""
    counter: FlashCounter | None = None

    async def calculate(self, fn, *args, **kwargs):
        if self.counter is None:
            return fn(*args, **kwargs)
        return await asyncio.to_thread(fn, *args, **kwargs)

    def __post_init__(self) -> None:
        if (
            type(self.input_token_budget) is not int
            or self.input_token_budget < 1
        ):
            raise ValueError("input_token_budget 必须是正整数。")

    def estimate(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None) -> int:
        return self.estimate_with_source(messages, tools)[0]

    @property
    def calibrated(self) -> bool:
        return self.model == FLASH

    def _matching_sample(self, messages, tools) -> PromptSample | None:
        sample = self.sample
        if (not sample or sample.model != self.model or sample.endpoint_digest != self.endpoint_digest
                or sample.effort != (self.counter.effort if self.counter else None)
                or len(messages) < sample.message_count
                or _prompt_digest(messages[:sample.message_count], tools) != sample.digest):
            return None
        return sample

    def prefix_estimate(self, messages, tools) -> int | None:
        sample = self._matching_sample(messages, tools)
        if sample is None:
            return None
        suffix = messages[sample.message_count:]
        # JSON 列表增量计入首个逗号，去掉重复的空请求封装。
        local = _flash_estimate if self.calibrated else estimate_prompt_tokens
        extra = local(suffix) - local([]) + 1 if suffix else 0
        return sample.prompt_tokens + extra

    def estimate_with_source(self, messages, tools) -> tuple[int, str]:
        if self.calibrated and self.counter is not None and not image_count(messages):
            total = self.counter.count(messages, tools)
            if total is not None:
                sample = self._matching_sample(messages, tools)
                if sample is not None:
                    previous = self.counter.count(messages[:sample.message_count], tools)
                    if previous is not None:
                        return sample.prompt_tokens + max(0, total - previous), "prefix_tokenizer"
                return total, "tokenizer"
        prefix = self.prefix_estimate(messages, tools)
        if prefix is not None:
            return prefix, "prefix_usage"
        if self.calibrated:
            return _flash_estimate(messages, tools=tools), "calibrated"
        return estimate_prompt_tokens(messages, tools=tools), "local"
