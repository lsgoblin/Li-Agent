# 2026-12-23 CLI 发布前离线验收

分支 `codex/cli-release`，基线 `5872fd5`。关联 UI-01.4、CTX-03.3 和日任务 02～05。实现及自测待审核，未提交。参见[操作手册](../product/manual.md#cli-setup)和[专项测试](../../tests/coding_agent/test_cli_release.py)。

## 实现与过程

- P0 让 setuptools 从包属性读取版本，更新 uv 锁，分组根帮助。原 CLI 23 通过、1 跳过。新增测试发现 Typer 直接调用命令对象时会读 pytest 参数，改用空参数子上下文调用原 chat。输入或输出重定向时裸命令返回 2，stdout 为空。
- P1 复用 StartupEnv 和 Config，缺项异常保留 RuntimeError 兼容和原消息。向导确认后仅新建 .env，用户模型更新采用原设置锁和原子替换。检查取消、重复创建、坏 JSON、环境优先级、凭据脱敏与目录检查。
- P2 仓库未声明可信 CLI 发布源，未发现发布标签或发布工作流。update 返回 1，不将同名包当作来源。Typer 生成补全脚本，显式安装只创建独立文件。
- 初跑既有回归 179 通过、3 失败、3 跳过，见 [FIX-053](../fix/README.md#fix-053)。改用仓库内临时目录时还受项目规则和 Git 根影响，加上新入口测试共 6 失败。修正入口后在仓库外临时目录、200 列下 193 通过、3 跳过。随后将已切换临时工作目录的两项文件输入改成相对路径，RPC 使用专用合成标记，保留原输出与会话断言。

## 安装与终端

macOS arm64、CPython 3.12.16，源码锁定 Typer 0.27.3。隔离 HOME 后显式指定 uv 已缓存的解释器目录。离线锁检查、wheel 构建、全新虚拟环境离线安装通过（Typer 0.29.5）。在仓库外核对元数据、命令和模块版本均为 0.1.0，帮助、空配置、管道与更新退出码符合手册。伪终端初跑等待终端响应超时，关闭光标位置探测并持续读取输出后，init、设置及清除模型、裸命令与 chat 欢迎页 Ctrl+C 退出均通过。合成连接 doctor 和 config show 通过。Bash 实际补出 doctor，Zsh 加载注册，Fish 和 pwsh 仅检查脚本生成与文件创建。

未使用真实密钥，未验证模型能力、实际更新比较、Windows、Linux 或全量套件。未修改真实用户配置、Shell 启动文件或全局安装。

## 默认环境复验

空白临时 HOME、默认列宽与 macOS 默认临时目录，CLI、chat、凭据、RPC、JSONL、配置与技能设置合计 193 通过、3 项真实 API 跳过。复验命令在清除外部凭据的独立环境运行。

```bash
pytest -q -rs tests/coding_agent/{test_cli*,test_chat*,test_credentials.py,test_rpc.py,test_json_events_cli.py,test_config.py,test_skill_settings.py}
```

<a id="cli-review"></a>

## 2026-12-23 自审与真实 API 复验

日任务 06，用户授权自行审核与真实 API。复读 02～05 的差异、台账和验收记录。05 主表已记待审核，但说明仍写待验证，已补正。

- [FIX-054](../fix/README.md#fix-054) 在临时目录重现。新增空模型用例初跑 2 失败、1 通过。统一非空和可打印性校验后，14 项发布专项通过。空 ID 在确认及写入前返回 2。
- 隔离脚本首轮 3 项真实测试失败，最小单例诊断为 HTTP 403。复核原环境发现脚本漏传已配置的 NO_PROXY，恢复该变量后沿用相同端点、模型和凭据。真实 run、chat 追问与重开、模型与 Bash 中断 3 项通过，另跑 run 限步、resume、show 1 项通过。仅使用临时工作区，未改原配置。真实用例验证的是源码测试入口。
- 重建 0.1.0 wheel，在新虚拟环境复验两个入口、版本元数据、帮助、管道行为、初始化、默认模型设置与清除、伪终端欢迎页及中止、doctor、config show、Bash 实际补全和 Zsh 注册。产物 SHA-256 为 `9aef1135a0119351bbd17a99d68593c44f10969f168fb0b2706d48a91fdd4b19`。
- 扩展回归在前述目录增加 test_session_cli、test_packages、test_plugin_commands、test_signed_packages。签名测试首次因缺少可选依赖跳过 6 项，在临时目录离线安装锁定的 cryptography 51.0.1，6 项单跑通过。最终合跑 274 通过、4 项 API 隔离跳过，这 4 项另行实测均通过。未运行全仓测试或 Windows、Linux 联验。

自审范围内未发现剩余阻断项。未完成独立审核，未暂存、提交、推送或发布。update 仍缺少可验证发布源。

## 提交记录

用户在收到自审及真实 API 复验结果后明确要求提交。提交前离线锁检查和 14 项 CLI 专项通过。功能提交 `4693487`，测试提交 `6ea3042`。文档单独提交，完整记录见当日台账 08。未合并、推送或发布。
