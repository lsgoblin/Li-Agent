"""现有单层、顺序委派的业务接口。"""

from .service import run_delegation
from .supervisor import DelegationUpdate

__all__ = ["DelegationUpdate", "run_delegation"]
