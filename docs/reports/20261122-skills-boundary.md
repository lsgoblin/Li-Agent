# Skills 边界回归报告（17-01）

- 日期/时区：2026-11-22 / Asia/Shanghai。
- 环境：Windows 11（10.0.26200）、Python 3.13.5、uv 0.11.30；`main/c510ac8`，开工时工作区干净。
- 范围：20261117-01 列出的边界——元数据/目录/冲突/忽略/链接、信任、工作区外只读、路径逃逸、长正文/预算、隐藏技能/显式调用、未知/失效、配置/刷新/历史/队列、审批/取消/锁/保存失败。
- 方法：先跑既有分组用例，再对没有自动化断言的边界补独立断言；只读调用发现与读取接口，不改产品代码。全部命令置空 `AGENT_API_KEY` 并排除 `live`，不请求模型。

## 1. 分组结果

| 组 | 边界 | 用例 | 结果 |
| --- | --- | --- | --- |
| G1 | 发现、忽略、冲突、链接 | `test_skills.py test_skill_discovery.py test_skill_ignore.py` | 35 passed、1 skipped（符号链接用例在 Windows 无创建权限） |
| G2 | 信任、配置、开关、读取边界 | `test_skill_settings.py test_skill_cli.py test_config.py test_skill_read.py test_read.py` | 45 passed |
| G3 | 列表、补全、刷新、历史、队列、调用 | `test_skill_cli_list.py test_skill_refresh.py test_skill_history.py test_skill_invocation.py` | 31 passed |
| G4 | 会话、审批、取消、锁、保存失败 | `test_session.py test_session_recovery.py test_approval.py test_app.py test_cli.py test_chat.py test_resume_app.py test_bash.py` | 101 passed |
| G5 | 本轮新增独立断言 | `test_skill_links.py test_skill_limits.py` | 5 passed |
| G6 | 全量离线 | `pytest -q -k "not live"` | 619 passed、3 skipped、62 deselected |

## 2. 覆盖缺口与新增断言

- `test_skill_links.py`（3 例）：目录联接（junction）指向根形成循环时发现能终止且保留真实技能；联接指向授权根之外时给出“目录链接越出授权来源”且不加载；目标被删除后的断链留下 error 诊断、不拖垮兄弟技能。原因：符号链接用例在未开启开发者模式的 Windows 上被跳过，此前只有一次性探针，未入库。
- `test_skill_limits.py`（2 例）：`SKILL.md` 超过 256 KiB 时诊断且不影响同目录其他技能；嵌套深度超过 32 层时诊断且不加载。原因：长正文此前只覆盖读取侧的资源上限（1 MiB、二进制），发现侧的技能文件上限与深度上限没有断言。
- 两个文件都只通过 `discover_skills` 观察行为，不修改产品代码，也不新增依赖。

## 3. 阻断与修复

未发现阻断缺陷，本轮无产品代码修改。三项风险边界均有用例通过：

- 权限：技能外部资源只读、写入被拒；目录替换与重建后旧授权不延伸（`test_skill_read.py`）。
- 重复执行：恢复沿用已保存的展开消息，不按磁盘新正文重建；锁与未决批次保护沿用既有用例（`test_session.py`、`test_session_recovery.py`）。
- 历史破坏：展开失败在新增消息前拒绝，失败前后 JSONL 字节一致（`test_skill_history.py`、`test_skill_invocation.py`）。

## 4. 未覆盖

- POSIX/WSL 与大小写不敏感文件系统：本机只有 Windows，未跑。
- 真实 ACL 收回：仍以故障注入代替（16-03 登记同一缺口）。
- 真实终端（TTY/ConPTY/原生窗口、40/80 列实渲染）与真实模型链路：属 17-02 范围，本报告不预填。

测试数量只说明对应检查通过，不代表功能完成或跨平台等价。
