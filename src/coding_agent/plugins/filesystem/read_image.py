"""Decode a bounded local screenshot before attaching it to a tool result."""

from io import BytesIO
from pathlib import Path

from PIL import Image

from agent_core.tools import Tool, ToolResult
from coding_agent.host.disk import run_disk
from coding_agent.host.images import load_image
from coding_agent.host.safety import Decision, SafetyPolicy

FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
MAX_EDGE = 8192
MAX_PIXELS = 16_000_000


def _read(path, workspace_root, full_access):
    root = Path(workspace_root).resolve(strict=True)
    source = root / path
    target = source.resolve()
    policy = SafetyPolicy(str(root), full_access)
    if policy.check_path(source, expected=target) is not Decision.ALLOW:
        return ToolResult(False, (
            f"图片路径超出授权范围：{path}。当前工作区：{root}。"
            "请使用工作区内的图片和相对路径。如允许生成截图，请将截图和裁剪结果保存到"
            "工作区内的 .li-checks/ 目录，再读取 .li-checks/文件名.png。"
        ))

    def decode(data, mime):
        fmt = FORMATS.get(source.suffix.lower())
        if not fmt or mime != "image/" + fmt.lower():
            raise ValueError("扩展名与图片格式不符，请使用 PNG、JPEG 或 WebP。")
        with Image.open(BytesIO(data), formats=[fmt]) as image:
            width, height = image.size
            if max(image.size) > MAX_EDGE or width * height > MAX_PIXELS:
                raise ValueError("图片过大，请缩小到单边 8192、总计 1600 万像素以内。")
            if getattr(image, "is_animated", False):
                raise ValueError("请提供单帧截图。")
            image.verify()
        with Image.open(BytesIO(data), formats=[fmt]) as image:
            image.load()

    attachment = load_image(target, validate=decode)
    if source.resolve(strict=True) != target or policy.check_path(target) is not Decision.ALLOW:
        raise ValueError("图片路径已变化。")
    return ToolResult(True, f"已读取图片 {source.name} ({attachment.mime}, {attachment.size} B)",
                      images=[attachment.to_record()])


async def execute(path: str, *, workspace_root: str, full_access=False):
    if not isinstance(path, str) or not path.strip():
        return ToolResult(False, "请提供图片路径。")
    try:
        return await run_disk(_read, path, workspace_root, full_access)
    except (OSError, ValueError, RuntimeError, SyntaxError, Image.DecompressionBombError) as exc:
        return ToolResult(False, f"图片读取失败，请检查文件或重新导出截图：{exc}")


READ_IMAGE = Tool(
    "read_image", "查看本地静态图片（PNG/JPEG/WebP，最多 5 MiB）。优先传工作区相对路径，如 .li-checks/page.png。",
    {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"],
     "additionalProperties": False}, execute,
)
