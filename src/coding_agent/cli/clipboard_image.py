"""Windows 剪贴板图片读取；其他平台明确不支持，不伪造能力。"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from coding_agent.core.images import ImageAttachment, load_image

_SCRIPT = """Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$image = [System.Windows.Forms.Clipboard]::GetImage()
if ($null -eq $image) {{ [Console]::Error.WriteLine("no-image"); exit 3 }}
try {{
  $image.Save("{target}", [System.Drawing.Imaging.ImageFormat]::Png)
}} finally {{
  $image.Dispose()
}}
"""


def load_clipboard_image() -> ImageAttachment:
    """读取当前 Windows 剪贴板图片；无图片或平台不支持时抛出带原因的 ValueError。"""
    if os.name != "nt":
        raise ValueError("剪贴板图片粘贴目前仅支持 Windows；请用 /image <路径> 附加图片文件。")
    with TemporaryDirectory(prefix="li-agent-clipboard-") as directory:
        target = Path(directory) / "clipboard.png"
        script = Path(directory) / "clipboard.ps1"
        script.write_text(_SCRIPT.format(target=str(target)), encoding="utf-8-sig")
        try:
            completed = subprocess.run(
                ["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                capture_output=True, text=True, timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"无法读取剪贴板图片：{exc}") from exc
        if completed.returncode == 3 or "no-image" in completed.stderr:
            raise ValueError("剪贴板没有图片；请先复制图片，或使用 /image <路径>。")
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            raise ValueError("无法读取剪贴板图片" + (f"：{detail}" if detail else "。"))
        if not target.is_file():
            raise ValueError("剪贴板图片未能保存到临时文件。")
        return load_image(target)
