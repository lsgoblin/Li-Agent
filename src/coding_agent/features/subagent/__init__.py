"""现有单层、顺序委派的业务接口。"""

from .service import run_delegation
from .supervisor import DelegationUpdate
from .tasks import (
    Control, append_delivery, delivery_request, hide_content, list_children, register, result_record,
    stop_child, unregister, verify_completion,
)

__all__ = ["Control", "DelegationUpdate", "append_delivery", "delivery_request", "hide_content", "list_children",
           "register", "result_record", "run_delegation", "stop_child", "unregister", "verify_completion"]
