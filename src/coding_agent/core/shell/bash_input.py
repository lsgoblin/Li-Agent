"""公开 Bash 输入校验；旧参数只允许从已绑定的历史审批读取。"""

import math

MAX_TIMEOUT = 2147483.647
DEFAULT_TIMEOUT = 120


def validate_arguments(arguments: dict, *, allow_legacy: bool = False) -> None:
    allowed = {"command", "timeout"} | ({"timeout_sec"} if allow_legacy else set())
    if not isinstance(arguments, dict) or set(arguments) - allowed:
        raise ValueError("Bash 参数包含未声明的字段。")
    command = arguments.get("command")
    if not isinstance(command, str) or not command.strip() or "\x00" in command:
        raise ValueError("command 必须是非空字符串且不能包含空字节。")
    if "timeout" in arguments and "timeout_sec" in arguments:
        raise ValueError("timeout 与历史 timeout_sec 不能同时提供。")
    if "timeout_sec" in arguments:
        value = arguments["timeout_sec"]
        if type(value) is not int or not 0 < value <= MAX_TIMEOUT:
            raise ValueError("历史 timeout_sec 必须是范围内的正整数，请人工核对请求。")
    if "timeout" in arguments:
        value = arguments["timeout"]
        if type(value) not in (int, float) or not 0 < value <= MAX_TIMEOUT or not math.isfinite(value):
            raise ValueError(f"timeout 必须是有限正数，最大 {MAX_TIMEOUT} 秒。")


def execution_arguments(arguments: dict, *, contract: int | None = None) -> dict:
    """不修改历史原参数；只有通过精确绑定审批后才使用返回值。"""
    validate_arguments(arguments, allow_legacy=True)
    if "timeout_sec" in arguments:
        return {"command": arguments["command"], "timeout": arguments["timeout_sec"]}
    if "timeout" not in arguments and contract == 5:
        return {**arguments, "timeout": DEFAULT_TIMEOUT}
    if "timeout" not in arguments and contract not in (2, 3):
        return {**arguments, "timeout": 60}  # 旧版省略参数的实际含义
    return dict(arguments)
