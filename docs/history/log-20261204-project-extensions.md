# 可执行项目扩展授权

- 日期：2026-12-04 / Asia/Shanghai。关联任务：CTX-04.2。基线：`2edc9a3`（已审 CTX-03 tree `b5f25408`）。
- 只建立最小可执行扩展边界：项目根 `.coding-agent/extensions/extension.py` 提供同步 `register(registry)`，复用既有 `ToolRegistry.register(Tool)` 注册工具。不扩为完整 EXT-03.2 插件生态、包管理或远程装载。
- 新增独立用户级决定 `trustedProjectExtensions`，按真实项目根匹配。单次 `--trust-project-extensions/--no-trust-project-extensions` 仅作用于当前命令选中的根；`trust-extensions --allow|--deny` 持久化。项目设置、`trustedProjectResources`、旧 `trustedProjects` 与静态资源包安装都不授予可执行信任。
- 入口解析后必须是项目根内普通文件；目录或文件链接越界拒绝。入口缺失、超限、导入失败、缺少或非可调用 `register`、注册异常与工具重名只产生诊断并跳过；注册先写入临时注册表，异常不留部分工具，基础工具不受影响。
- `run`、`resume`、`rpc`、`chat` 接入单次参数；chat 切换项目后不沿用启动授权。`_execute`、`_expand_user_input`、`compact_session` 与 `summarize_branch` 使用同一加载器，`turn_start` 事件携带 `extension_diagnostics`。恢复、压缩、分叉摘要与审批后继续按会话绑定工作区判定。
- 扩展在 Python 宿主进程内以当前用户权限运行，是用户显式授信代码，不宣称沙箱；不扩大工具权限，Bash 仍单独审批。
- 新增定向测试覆盖未授权零执行、项目自授权无效、链接逃逸、入口缺失/无效、加载与注册异常隔离、工具重名、显式与持久授权、撤销、scope 不转授、CLI 参数与诊断。首次定向 2 项失败分别为入口缺失诊断缺失与联接测试目标布局错误，修正后 11 项通过。
- Python 3.12.4 串行离线全量 861 通过、59 跳过。未执行外部模型、真实终端或 POSIX 跨平台验收；扩展无沙箱是明确设计边界，不作为已验证隔离能力。
- 交付待独立审核，尚未提交。实现契约见[可执行项目扩展](../spec/context.md#可执行项目扩展)，过程见[当日台账](../tasks/20261204-tasks.md#20261204-02)。
