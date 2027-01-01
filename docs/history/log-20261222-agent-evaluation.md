# 运行框架评测设计与样例检查

> 以下保留 `codex/agent-evaluation` 的历史记录。原文 D27 是独立分支内编号。集成时保留该分支 `06deaba` 的评测提案，主线决策另见 [D42](../design/decisions.md#d42)。末行审核和提交状态仅反映当时快照。

2026-12-22，独立分支 codex/agent-evaluation，从 main 5872fd5 开始。安全候选 codex/security-acceptance 为 4d2dc7e，未引入候选代码，未操作 codex-test。正式跑分前重新核对完整版本、模型快照和专用环境。

- 交付[协议](../design/agent-evaluation.md)、[上游核对](../design/evaluation/sources.md)、[验收与实施顺序](../design/evaluation/acceptance.md)及[报告模板](../design/evaluation/report.md)。原计划保持原文，导航改指新版，决策追加 D27。未改产品功能和现有 runner。
- 本机 ARM64，Python 3.12.16。首次离线命令因未安装 dev 组找不到 pytest。改用 `uv run --offline --frozen --extra dev python -m pytest -q tests/evals -k "not live_eval"`，两次均 25 通过、2 项真实 API 测试排除。默认离线列表为原 1 题，Aider 列表 5 题，样例目录单列 1 题。
- 依验收页运行 smoke，报价五组正负判定符合预期，四条审批样例完成结构和预期计数检查。复算合成向量、资源比例与试点预算，核对新增相对链接、表格、YAML 和空白字符。外部来源按网页核查，未验证下载权限及可持续性。
- 没有执行 MCP 故障场景、真实模型三方探针、容器或上游跑分。未验证跨平台、实际金额或性能。P0 至 P2 为后续计划。交付待审核，未提交、合并或推送。
