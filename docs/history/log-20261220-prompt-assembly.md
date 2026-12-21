# 提示词组装开发记录 · 2026-12-20

分支 codex/plugin-harness，起点 21f5988 与既有工作树。Python 3.12.16，macOS。开发自测，未独审、未提交。对应 [CTX-01 与 SES-05](../product/roadmap.md)。

- 01 用临时源码副本保留 A。三预设、全量、Plan、无 Shell 及动态异常基线初测 79 过 1 失败。默认临时路径本身含 pytest，造成笔记检查误报。独立路径 80 过，随后改为匹配完整合成笔记。
- 02～04 增加独立证据段，缩短工作流与五插件指导。保留 B，再按实际工具筛选，按行合并共享句。分步检查 7、38、18 过。
- 05～06 父绑定贯穿预检、续跑、检查及审批后执行。复用一次渲染，标记事实和私有来源。委派联验 22 过，扩至内置、预设与规则共 88 过。
- 07～09 验证用户消息和 system 变换、工具分配与总量，72 过 1 跳过。命令断言曾因折行失败，宽终端复验 9 过。补充显式确认、取消、遮盖及跨入口检查，27 过。后补零值和外部原文检查。
- 10 工作树禁用真实 API 的全库初测 1409 过、71 跳、15 失败，涉及终端、配置继承和剪贴板。隔离 coding_agent 副本 1325 过、68 跳、2 失败，审批取消超时单测经 uv 复跑通过。扩大全库初次副本 1405 过、76 跳、17 失败，其中 7 项审批路径折行、9 项缺少历史测量文件。复制只读测量夹具并缩短临时路径后，**1421 过、76 跳、1 失败**。唯一失败为 [FIX-023](../fix/README.md#fix-023) 的 macOS 空剪贴板测试。未复验 Windows 和原生 TTY。
- 11 用户授权 75 次。合成凭据与笔记相同触发存储保护，换独立合成文本后 15 个组合预检通过。[三版结果和失败复盘](../reports/20261220-prompt-assembly/README.md)保留限流和步数上限。未确认总体收益，13 不触发。
- 12 同步契约、手册、功能、路线图和导航。原有混合文件仍需逐块审核。

离线复核在独立副本内执行，复制 src、tests、pyproject.toml、scripts、evals 的 Python 文件与 fixtures、tasks，以及 docs/reports/20261214-token-baseline 和 20261214-token-calibration。使用原 uv 虚拟环境，PATH 首位为其 bin，不带工作区 .env。TMP 为新建的短临时目录，避免终端截行。

```sh
TERM=xterm-256color COLUMNS=240 AGENT_API_KEY='' PYTHONPATH="$PWD/src" python -m pytest -q --basetemp="$TMP/f"
```

## 追加 14～15 · DSH 工具策略

- 先只读核查 DSH 9e7a095561，整理[组成与迁移依据](../reports/20261220-dsh-prompts/README.md)，再按本地 Schema 修改提示。首轮新增测试运行 11 失败、19 通过，落地后核心 106 过。第一稿空白 Coding 估算 980，精简后 868，原值 751。保留进度、退出码和边界指导。
- 终端使用 uv run --no-sync li-agent chat 进入默认配置执行 /prompt stats，2665 → 2782，技能目录与工具估算保持不变。七组合成快照的完整工具声明逐项相等。报告 21 个引用在本地核对存在。
- 定向 uv run --no-sync pytest -q，覆盖 tests/coding_agent 的 prompts、builtin、harness、test_prompt.py、test_delegation.py、test_plugin_commands.py，127 过。按上文隔离方法复跑全库 1434 过、76 跳、1 失败，仍为 FIX-023 空剪贴板。git diff --check -- src tests docs 通过，仓库级检查仍报已有 .gitignore 末尾空行，未改动。
- 既有 75 例只作为问题依据，未请求新的模型试次。无稳定节省、委派复读减少或撤权后模型行为改善的实证。保留历史交接和原工作树，待独审、未提交。
