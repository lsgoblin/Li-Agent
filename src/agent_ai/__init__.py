"""模型接入层：提供模型通信与统一事件，不依赖运行时或编程应用。"""

from .types import StreamEvent, Usage

__all__ = ["StreamEvent", "Usage"]
