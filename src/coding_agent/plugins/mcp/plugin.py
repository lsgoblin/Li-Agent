"""Static interface only. No connection or optional client is opened at registration."""

from typing import Callable, NamedTuple

from .client import discover, prepare_approved
from .policy import status


class Adapter(NamedTuple):
    status: Callable
    discover: Callable
    prepare_approved: Callable


def register(ctx):
    ctx.resources.register(Adapter(status, discover, prepare_approved))
