"""chat 内建命令的唯一名称与说明来源。

扩展命令注册时用同一集合做保留名冲突检查，避免 chat、run 等入口各持一份
带斜杠或不带斜杠的副本而漏判。名称统一不带前导 `/`。
"""

from ..builtin.policy import AGENTS_ID, selected
from ..builtin.registry import PLUGIN_COMMANDS, PROJECT_COMMANDS
from ..plugin_runtime.discovery import configured

_GROUP_HELP = "group [start JSON | show 组ID | stop 组ID [成员] | deliver 组ID]"

COMMANDS = {
    "/permissions": "查看或切换权限 /permissions [模式 [ask|never]]",
    "/help": "显示帮助",
    "/plugins": "插件列表，info/enable/disable <ID>、reload、doctor",
    "/mcp": "查看本地 MCP 授权，/mcp tools 启动已授权服务并检查工具",
    "/tools": "查看生效工具与来源",
    "/prompt": "查看提示段、估算和预览：/prompt [sections|stats|show [raw]]",
    "/presets": "列出可用预设和当前选择",
    "/capabilities": "查看当前模型、权限、插件与工具",
    **{name: description for name, (_, description) in PROJECT_COMMANDS.items()},
    **{name: description for name, (_, description) in PLUGIN_COMMANDS.items()},
    "/model": "查看或切换模型：/model [名称]；/model refresh 刷新目录，切换后用 /resume 继续",
    "/effort": "查看推理档位，/effort refresh 探测（可能计费），/effort <档位> 调整，/effort default 恢复端点默认",
    "/session": "查看当前会话",
    "/sessions": "列出当前工作区会话，最近修改的在前",
    "/skills": "查看技能列表；/skills refresh 重新扫描磁盘（不请求模型）",
    "/prompts": "列出提示模板；使用 /prompt:名称 [参数] 调用",
    "/image": "附加图片：/image <路径>；/image 查看待发送；/image clear 清空",
    "/paste-image": "从 Windows 剪贴板附加图片（仅 Windows）",
    "/reload": "重载 UI 设置、技能、提示模板与受信扩展（空闲时生效，不请求模型）",
    "/name": "命名当前会话：/name <名称>",
    "/fork": "创建分支：/fork [轮次]、/fork --message N 或 /fork --node N，可加 --summary",
    "/branch-summary": "查看已有分支摘要；尚未成功时生成或重试（需要模型）",
    "/history": "列出完成轮次；--messages 列用户消息；--all 列全部节点及可选状态",
    "/tree": "查看当前工作区的会话分支与当前会话位置",
    "/export": "导出当前会话：/export <路径.html 或 路径.jsonl>",
    "/share": "本地预览会话分享文本：/share；核对后输入 /share copy 复制至 Windows 剪贴板",
    "/import": "导入 JSONL 文件到会话存储：/import <文件路径>",
    "/compact": "主动压缩历史：/compact [保留重点]",
    "/steer": "运行中调整方向：/steer <消息>（运行中普通输入也视为方向调整）",
    "/follow": "排队后续消息：/follow <消息>",
    "/pending": "查看尚未消费的输入",
    "/subagents": f"roles、role 名称、models、auto [on|off]、start 角色 [--model 模型] 任务、{_GROUP_HELP}、[show] ID [页码]、turn ID 轮次、send/steer/follow ID 消息、stop ID、deliver ID",
    "/take": "将排队消息放回输入区：/take [steer|follow]",
    "/clear-queue": "清空尚未消费的输入",
    "/resume": "在当前进程恢复适用的未完成轮次",
    "/new": "切换到新会话（提交第一条消息时创建）",
    "/open": "打开已完成的会话：/open <会话 ID|last>，可加 --summary 携带离开分支摘要",
    "/exit": "退出",
}

# 扩展命令名不带 `/`，与 register_command 的校验规则一致。
COMMAND_NAMES = frozenset(name.removeprefix("/") for name in COMMANDS)


def visible_commands(config):
    """隐藏未启用的插件命令，同时保留全部受保护名称。"""
    # /memory 默认仍可查看授权说明，实际读取与修改另外核对项目授权。
    visible = {key: text for key, text in COMMANDS.items()
               if (key not in PLUGIN_COMMANDS or selected(config, PLUGIN_COMMANDS[key][0]))
               and (key not in PROJECT_COMMANDS or configured(config, PROJECT_COMMANDS[key][0]))}
    if not selected(config, AGENTS_ID):
        visible["/subagents"] = visible["/subagents"].replace(_GROUP_HELP, "group [show 组ID | stop 组ID [成员]]")
    return visible
