"""计时覆盖模块导入、注册及可选的激活，不保存入口内容或异常正文。"""

from functools import wraps
import logging
from time import perf_counter


def timed_entry(register):
    @wraps(register)
    def load(runtime, entry, *args, **kwargs):
        started = perf_counter()
        ok = False
        try:
            problems = register(runtime, entry, *args, **kwargs)
            ok = not problems
            return problems
        finally:
            runtime.load_ms = (perf_counter() - started) * 1000
            logging.getLogger("coding_agent.plugins").log(
                logging.INFO if ok else logging.WARNING,
                "plugin=%s loaded=%s elapsed_ms=%.2f",
                runtime.descriptor.id if runtime.descriptor else entry.name, ok, runtime.load_ms,
            )

    return load
