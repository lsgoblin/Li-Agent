"""现有单层、顺序委派的业务接口。"""

from .tools import create_delegate_tool, delegation_result
from .service import run_delegation
from .roles import load_role, role_names, schema
from .supervisor import DelegationUpdate
from .tasks import (
    Control, append_delivery, delivery_request, group_link, hide_content, list_children, register, result_record,
    queue_steering, reusable, stop_child, unregister, verify_completion,
)

__all__ = ["Control", "DelegationUpdate", "append_delivery", "delivery_request", "group_link", "hide_content", "list_children",
           "queue_steering", "register", "result_record", "reusable", "run_delegation",
           "stop_child", "unregister", "verify_completion"]
