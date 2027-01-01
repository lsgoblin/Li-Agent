# DSH 的 Li-Agent 工具

此可选 Host 插件注册 `li_agent`。它通过当前工作区发起独立的 Li-Agent 会话，使用 Li-Agent 的模型和额度，不会共享 DSH 对话历史。只有安装插件并信任这两个程序后才使用。

## 配置

将本目录作为本地插件包加载，在 DSH 插件页确认已启用，再新建会话查看工具列表。插件只用 Node 内置模块。宿主读取 [cordis.patch.yml](cordis.patch.yml) 中的配置，非默认安装位置需要改成受信任的绝对路径。

| 字段 | 默认值 | 作用 |
| --- | --- | --- |
| `launchDir` | 当前用户主目录下的 `Li-Agent` | CLI 的启动目录，可在这里读取其自己的连接配置 |
| `cliPath` | 启动目录下的 `.venv/bin/li-agent`，Windows 使用 `.venv/Scripts/li-agent.exe` | 明确指定要运行的 CLI |
| `defaultPermissions` | `read-only` | 宿主授予的默认权限及上限。只有宿主改为 `workspace-write` 才可请求写入 |

## 调用与限制

调用 `li_agent(task, permissions?, workspace?)`。任务应包含目标与约束。默认使用宿主提供的当前会话工作区。可选的绝对路径只能指向同一目录。没有会话工作目录时拒绝启动。任务通过标准输入提交，插件仅读取 CLI 的 JSON 事件。成功时返回最后一条完整回答与会话、停止原因和退出码。失败或等待审批时不返回中间回答和错误原文。审批由用户在 Li-Agent 内处理，工具不会替用户批准。

- 工具直接启动外部进程，绕开 DSH 的 Bash 沙箱和命令审批，因此默认只读。Li-Agent 的读写、审批和进程限制见[权限说明](../../docs/product/manual.md#权限模式与审批)。
- 不把 DSH 的连接密钥、进程注入选项等传给 CLI。仅保留路径、用户目录、临时目录和区域设置等必要环境。Li-Agent 仍会读自己的用户配置、凭据、项目规则和会话目录。请确认工作区内容允许发送到其模型。
- 调用明确关闭项目资源、项目可执行扩展和项目技能信任。已信任的用户级设置仍然生效。只读模式不能替代操作系统沙箱。
- 本地验证可在仓库根运行 `node --test tests/dsh/li-agent-tool.test.mjs`。真实只读复验范围见[主线迁移记录](../../docs/history/log-20270101-main-integration.md)。
