from hashlib import sha256
import os
from pathlib import Path

from agent_ai.tokenization import FLASH, FlashCounter

from ....core.context import CompactPolicy


def policy(config):
    directory = os.getenv("AGENT_DEEPSEEK_TOKENIZER_DIR", "").strip()
    counter = FlashCounter(Path(directory), config.reasoning_effort) if directory and config.model == FLASH else None
    return CompactPolicy(config.input_token_budget, model=config.model, counter=counter,
                         endpoint_digest=sha256(repr((config.base_url, config.reasoning_effort)).encode()).digest())


def register(ctx):
    ctx.services.register("context.policy", lambda _: policy)
