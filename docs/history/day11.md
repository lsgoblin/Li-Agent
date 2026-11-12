# Day 11 · Li-Agent 项目更名（2026-11-12）

用户明确要求项目改名为 Li-Agent 并提交，后续确认目录目标为 D:/test/Li-Agent。实施起点 main / 414db490f067e90d8150d1024b323ee912ea687e，暂存区为空；原有独立修改保留。

## 改名范围

- 产品名 Li-Agent，Python 发行包名 Li-Agent（安装规范化名称 li-agent），命令入口 li-agent。
- 更新项目元数据、uv.lock、CLI 帮助及当前 README/使用说明/产品文档中的名称和启动命令。
- Python 包 coding_agent、python -m coding_agent 入口、AGENT 环境变量、~/.coding-agent 用户规则与 .agent-sessions 会话位置及格式保持兼容；Pi 参考项目和历史记录的原名保留。
- 文件夹移动两次均被 Windows 拒绝，提示有进程占用。用户明确允许先完成项目中其余命名，因此本地目录仍为 D:/test/coding-agent，尚未改为 D:/test/Li-Agent；未结束用户进程或改动参考仓库。

## 验证与提交范围

uv.lock 的项目名称已同步，uv lock --check --offline 通过，依赖版本不变。首次离线重新解析因依赖缓存不全失败；原依赖锁同步名称后校验通过。无构建隔离的安装尝试因当前环境没有 setuptools 失败，随后常规 uv sync --locked --extra dev 成功构建并替换旧发行包，无需修改依赖。

uv run --locked li-agent --help 与 uv run --locked python -m coding_agent --help 均正常显示命令及新产品名。CLI、会话 CLI、配置离线回归 34 passed / 3 deselected；未请求真实模型 API，本次不宣称新增 Agent 行为验收。

仅暂存改名文件/hunk 并按用户明确指令提交，提交信息使用中文，不 push、不改写 414db49。既有 config.py 默认步数 40→80、旧文档/Notes/交接和 11-12 五项计划等独立内容不纳入本次提交。本次不实施既有五项产品计划，具体日任务沿用工作区台账 20261112-06；提交结果以 Git 记录为准。
