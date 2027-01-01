"""可信副本的离线冒烟检查。正式执行需将候选代码移到隔离环境。"""

from pathlib import Path
import subprocess
import sys


def check(args: list[str], code: int, expected: str) -> None:
    result = subprocess.run(
        [sys.executable, "-B", *args], capture_output=True, text=True, timeout=2
    )
    if (result.returncode, result.stdout) != (code, expected):
        raise SystemExit(f"报价接口或输出不符，检查参数 {args!r}")


if __name__ == "__main__":
    for path in ("pricing.py", "quote.py"):
        if not Path(path).is_file() or Path(path).is_symlink():
            raise SystemExit(f"缺少普通文件 {path}")
    api = "from pricing import total; "
    check(["-c", api + "print(total(7, 3))"], 0, "21\n")
    check(["quote.py", "7", "3"], 0, "21\n")
    for cents, count, discount in [
        (1, 3, 50), (9, 0, 10), (19, 2, 100), (2**54 + 3, 7, 0), (2**54 + 3, 7, 13)
    ]:
        expected = f"{cents * count * (100 - discount) // 100}\n"
        call = f"total({cents}, {count}, discount={discount})"
        check(["-c", api + f"x = {call}; print(x if type(x) is int else None)"], 0, expected)
        check(["quote.py", str(cents), str(count), "--discount", str(discount)], 0, expected)
    for invalid in (-1, 101):
        check(["-c", api + f"\ntry: total(1, 1, {invalid})\nexcept ValueError: print('ok')"], 0, "ok\n")
        check(["quote.py", "1", "1", "--discount", str(invalid)], 2, "")
    check(["quote.py", "1", "1", "--discount", "0.5"], 2, "")
