# 最终测评计划

- 最终修改日期：2026-11-25（Asia/Shanghai）。
- 状态：最终计划，尚未执行；功能点全部完成后启动。
- 冻结：执行前冻结；如需变更，新建版本并在文档导航登记，不直接改写本文件。
- 定位：Li-Agent 的最终公开测评方案，不含回归测试，不与历史报告混算。
- 执行顺序：本地 Docker 小样本验证 → 云端全量测评 → 统一报告。
- 旧报告：全部作为历史快照归档，不迁移、不改写；新结果另写报告。

## 1. 目标与范围

目标：在最新、仍有区分度的公开集上测 Li-Agent 的架构能力，给出可复现、可解释的成绩，而不是模型自评或小样本演示。

范围：

- **主集**：SWE-bench Pro V2（Python）237 题全量。
- **基线**：mini-swe-agent 同模型、同协议，跑固定 25–30 题子集，用于隔离“模型能力”与“脚手架能力”。
- **辅集（可选）**：Terminal-Bench 4.1 CPU-only 8–10 题，仅在主集完成后有余量时执行。
- **报告**：Report v2，一份最终报告 + 证据目录。

不做：

- 不做回归测试，不保留旧 runner 的回归层。
- 不迁移旧报告，不与 Aider/Verified 历史成绩混算。
- 不提交排行榜，不宣称榜单排名。
- 不用模型判分决定通过，不修改测试，不为分数关闭安全规则。

## 2. 为什么选 SWE-bench Pro V2

| 维度 | SWE-bench Pro V2 | 旧集（Verified / Aider） |
| --- | --- | --- |
| 更新时间 | 2026-09-22 | 2025-02 / 2024-12 |
| 规模 | 642 题；Python 237 | 500 / 225 |
| 难度 | 长程、多文件、真实 PR；公开榜头部约 61.5% | 已饱和，头部 80–90%+ |
| 污染风险 | 较新、商业/非主流仓库，抗污染设计 | 公开久，训练污染风险高 |
| 判定 | 隐藏 fail-to-pass / pass-to-pass；干净镜像重放 | 测试判定，但题目偏单轮 |

结论：旧集体现不出脚手架差异；Pro V2 仍有约 38 个百分点 headroom，适合作为最终公开成绩。

## 3. 评测架构

```text
Phase 0：本地 Docker（小样本）
  ├── Harbor 0.27.0
  ├── oracle 3/3、nop 0/3
  └── Li-Agent 3–5 题 pilot
        │
        ▼
Phase 1：云端 Modal（全量）
  ├── Pro V2 Python 237 题
  ├── mini-swe-agent 基线 25–30 题
  └── 可选 TB 4.1 CPU-only 8–10 题
        │
        ▼
Report v2 + 证据目录
```

组件职责：

- **Harbor**：任务编排、容器、verifier、patch replay、结果汇总。
- **Modal**：云端 sandbox；解决本地磁盘、并发和分阶段网络策略。
- **Li-Agent 适配器**：在任务容器内安装并运行 Li-Agent，产出 patch。
- **mini-swe-agent**：同模型基线，用于对照。
- **Report v2**：统一元数据、指标、失败分类和证据链接。

## 4. 数据集与版本

### 4.1 主集

| 项目 | 值 |
| --- | --- |
| 数据集 | `ScaleAI/SWE-bench_Pro` |
| config | `default`（V2） |
| revision | `2d52cb3df914a3fcf80c7f66738b3a88ae37fc50` |
| 规模 | 642 题；其中 Python 237 题 |
| 任务格式 | Harbor task（instruction + Dockerfile + verifier + gold patch） |
| 镜像 | `ghcr.io/scaleapi/swe-bench_pro-v2:<instance_id>`，linux/amd64 |
| 协议 | agent 阶段离线；只放行模型端点；每题 50 分钟；patch 在干净镜像重放判分 |
| 参考解 | `-a oracle` 应 642/642；空 patch `-a nop` 应 0/642 |

Python 237 题全量执行；不取 HARD-51（更难、样本更少，适合前沿模型区分，不适合当前阶段）。

### 4.2 辅集（可选）

| 项目 | 值 |
| --- | --- |
| 数据集 | `terminal-bench/terminal-bench-cpu@4.1.0` |
| 规模 | 63 题（CPU-only） |
| 用法 | 固定 8–10 题，主集完成后再跑 |
| 说明 | TB 4.1 为 2026-11-03 版本；只改 verifier，无增删题 |

## 5. Phase 0：本地 Docker 小样本

目的：验证链路、校准成本，不产出最终成绩。

步骤：

1. 安装并固定 Harbor：`uv tool install 'harbor[modal]==0.27.0'`；本机 Docker 可用。
2. 从 Python 237 题中按 repo/难度分层选 3–5 题，拉取镜像；确认 linux/amd64、磁盘、网络。
3. 对同一批题跑 `oracle`：应全部 resolved；跑 `nop`：应全部 unresolved。
4. 跑 Li-Agent 同一批题：记录 token、耗时、镜像大小、峰值内存/磁盘、失败原因。
5. 检查模型端点从容器可达；agent 阶段除模型端点外无外网。
6. 检查 patch 能被干净镜像重放判分。

Go / No-Go：

- oracle 全部通过、nop 全部失败 → 链路可信。
- Li-Agent 至少 1 题 resolved，或失败原因可解释 → 进入云端。
- 3–5 题全 0 → 暂停全量，先做能力诊断；不擅自换题集、不改判定。

本地 Docker 注意：

- 本地 Docker 对 V2 的 `network_mode = "no-network"` + 分阶段放行支持不完整；pilot 可以跑，但必须在报告中记录实际隔离状态。
- 正式全量用 Modal，避免把本地弱隔离的结果当成官方协议成绩。

## 6. Phase 1：云端全量

### 6.1 运行方式

- 使用 Modal：`harbor run -p v2/tasks -e modal -n 16 -a <li-agent-adapter> ...`。
- 并发从 8 起，稳定后升到 16；237 题拆成 4–6 批，每批 40–60 题，支持 resume。
- 每批结束保留 job 结果、patch、日志；清理容器与临时工作区。
- 模型端点通过 `--allow-agent-host` 放行；API key 用 Modal secret / `--ae` 注入，不写入镜像。

### 6.2 Li-Agent 适配器

- 基于 Harbor 自定义 Agent（优先 `BaseInstalledAgent`）。
- 容器内准备 Python 3.12 + Li-Agent wheel；工作区为 `/app` 或 `/testbed`（按任务）。
- 运行 `li-agent run "<instruction>" --workspace <repo> --max-steps <N>`。
- 运行结束导出：会话 JSONL、`git diff`、退出原因、token/步数。
- 安装失败必须显式报错，不能静默跳过。

### 6.3 基线

- mini-swe-agent + 同一模型、同一协议，跑固定 25–30 题子集。
- 基线只用于同题对照，不跑全量 237，避免费用翻倍。
- 报告写“同题基线差值”，不把基线分数当榜单成绩。

### 6.4 辅集

- 主集完成后，若时间/预算允许，跑 TB 4.1 CPU-only 8–10 题。
- 版本固定 `4.1.0`；不与 TB 4.0 或 2.x 混算。

## 7. 指标与报告

### 7.1 指标

- 主指标：`resolved / selected`（237 为分母，错误计入）；附 Wilson 95% 区间。
- 辅助：`resolved / graded`、patch 应用率、空 patch 率。
- 过程：平均步数、平均输入/输出 token、单题/总墙钟时间、并发数。
- 失败分类：`setup_error`、`patch_apply_failed`、`agent_timeout`、`agent_stop:<reason>`、`tests_failed`。
- 成本：token 数与时间；金额按实际单价另算，不写死。

### 7.2 Report v2

报告必须包含：

- 数据集 revision、Python 237 题清单/哈希、镜像 digest、Harbor 版本、模型名称与端点、执行日期、k、并发、超时。
- 总通过率与区间；按 repo/难度分布。
- 失败分类与典型轨迹（脱敏）。
- 同题基线对照；架构效应结论。
- 未覆盖项与限制（网络隔离、模型限流、任务难度、污染风险）。
- 证据路径：job config、trial result、patch、日志、会话 JSONL。

报告不包含：API key、完整会话正文、未脱敏的模型请求。

### 7.3 旧报告

- 旧报告全部归档，不修改、不迁移、不混算。
- 归档 = 文件保留在 `docs/reports/` 原位置，不再作为当前成绩引用；不新建 archive 目录、不移动文件。
- 新报告只引用“历史背景”，不把旧分数与新分数放在同一张成绩表里。

## 8. 预算与容量

### 8.1 Token 与费用

单题估算：输入 1M–4M，输出 30k–150k；237 题合计输入 237M–948M，输出 7.1M–35.6M。以下数字是估算，Phase 0 实测后按实际 token/镜像大小校准。

费用公式：

```text
费用 = 输入 token/1e6 × 输入单价 + 输出 token/1e6 × 输出单价
```

按单价档位粗算（不是报价）：

| 输入/输出单价（每 M token） | 237 题费用 |
| --- | --- |
| $0.3 / $1.2 | 约 $80–330 |
| $0.5 / $2.0 | 约 $130–550 |
| $1.0 / $4.0 | 约 $265–1,100 |
| $2.0 / $8.0 | 约 $530–2,180 |

另计：Modal 算力费；基线子集模型费；重试/限流导致的额外调用。

### 8.2 磁盘

- 237 个镜像压缩约 340GB；Docker 落盘约 400–650GB。
- 本地 pilot 只需 3–5 个镜像；全量建议 Modal，本地只留日志/结果。
- 若本地跑全量：需 1TB+ 可用磁盘，分批拉取、跑完清理；1TB 以下不建议。

### 8.3 时间

- 单题 10–50 分钟；237 题串行约 40–200 小时。
- 16 并发约 3–12 小时；32 并发约 1.5–6 小时；实际受模型限流、镜像拉取、任务长尾影响。

## 9. 风险与应对

| 风险 | 信号 | 应对 |
| --- | --- | --- |
| 任务过难，全 0 | pilot 0/5 | 暂停全量，先做能力诊断；不擅自换集/改判定 |
| 模型限流 | 429、超时集中 | 降并发、加退避、分批；确认 key 的 RPM/TPM |
| 镜像拉取慢/失败 | GHCR 超时 | 认证拉取、预拉、换网络；记录失败任务 |
| 磁盘不足 | Docker 写满 | Modal 优先；本地分批+清理；2TB 盘 |
| 网络隔离不严 | agent 可访问外网 | 用 Modal 分阶段策略；本地 pilot 记录实际状态 |
| Python 3.12 装不上 | requires-python 报错 | 容器内 uv 装 3.12；仍失败则暂停并记录 |
| Harbor 版本漂移 | API 变化 | 固定 0.27.0；升级前跑 oracle/nop |
| 污染/刷分 | 测试被改、空 patch | 官方 verifier、patch replay、哈希校验 |
| 密钥泄漏 | key 出现在日志/镜像 | secret 注入、日志脱敏、跑完轮换 |

## 10. 执行前置

功能点全部完成后，才启动本计划：

- 产品功能点完成并通过验收。
- 用户确认最终测评范围与预算。
- Modal 账号、API key、模型额度就绪。
- Harbor 0.27.0、Docker/Modal、Python 3.12 环境就绪。
- 旧报告已归档，不再修改。

## 11. 验收标准

1. Phase 0：oracle 全通过、nop 全失败；Li-Agent pilot 有可解释结果。
2. Phase 1：Phase 0 通过后，237 题全部执行完成，失败任务保留，不删不改；Phase 0 触发 No-Go 时 Phase 1 不启动，计划顺延。
3. 报告包含通过率与区间、失败分类、基线对照、证据路径、限制说明。
4. 数据集/镜像/Harbor/模型版本可追溯；可复跑。
5. 无密钥、无未脱敏会话正文进入报告或仓库。

## 12. 不做什么

- 不做回归测试，不保留旧 runner 回归层。
- 不迁移/改写旧报告，不与旧成绩混算。
- 不提交排行榜，不宣称排名。
- 不用模型判分决定通过；不改测试；不为分数关闭安全规则。
- 不在 `D:\test` 下新建目录；需要新目录时先确认。
