"""通过 Windows 剪贴板复制本地分享文本。"""

import os
import subprocess


_SCRIPT = "[Console]::InputEncoding = [Text.UTF8Encoding]::new($false); " \
          "Set-Clipboard -Value ([Console]::In.ReadToEnd()) -ErrorAction Stop"


def copy_text(text: str) -> None:
    if os.name != "nt":
        raise ValueError("自动复制仅支持 Windows，请手动复制终端中的预览文本。")
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-STA", "-Command", _SCRIPT],
            input=text.encode("utf-8"), capture_output=True, check=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("无法写入剪贴板，可重试 /share copy 或手动复制预览文本。") from exc
