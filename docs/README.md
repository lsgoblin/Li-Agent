# 文档导航

本项目现名 **Li-Agent**，命令入口为 `li-agent`。目标是用 Python 复刻一个像 Pi Coding Agent 一样可日常使用的终端产品；参照源码位于本地 `D:\test\Pi-Agent`，版本与差异见 [产品路线](product/roadmap.md#6-参照版本与范围边界)。

## 1. 文档规则

文档分两类，规则不同：

| 类别 | 目录/文件 | 规则 |
| --- | --- | --- |
| **活文档** | `product/features.md`、`product/roadmap.md`、`product/manual.md`、`spec/`、`design/architecture.md` | 只描述当前事实；禁止日期段落，禁止“本轮/今日/待审核/暂保持”等时效词 |
| **追加记录** | `design/decisions.md` | 只追加，不改写旧条；可带决策日期作为标识 |
| **快照** | `tasks/`、`history/`、`reports/` | 允许日期；写完即冻结，不回改；纠正结论写在新快照里 |

每个事实只有一个家：

| 事实 | 唯一位置 |
| --- | --- |
| 功能编号、状态、优先级、验收标准、已知限制 | [product/features.md](product/features.md) |
| 任务编号与完成证据 | [product/roadmap.md](product/roadmap.md) |
| 实现契约（参数、协议、阈值、格式） | [spec/](spec/) |
| 模块结构与设计取舍 | [design/](design/) |
| 用户操作方式 | [product/manual.md](product/manual.md) |
| 按日过程、审核与提交登记 | [tasks/](tasks/) |
| 阶段历史与交接快照 | [history/](history/) |
| 一次性验收与评测报告 | [reports/](reports/) |

写入规则：

1. 新事实先找“家”，没有家才新建文件，并在本页登记。
2. 功能状态只改 `features.md` 一处；`roadmap.md` 只追加任务编号与证据，不复制状态或统计。
3. 实现契约变更只改 `spec/`，其他文档用链接指向，不复制细节。
4. 按日过程只写进 `tasks/YYYYMMDD-tasks.md`；`history/` 与 `reports/` 写完不改。

## 2. 从哪里开始

| 目的 | 阅读入口 |
| --- | --- |
| 安装并使用产品 | [产品说明书](product/manual.md) |
| 每天开工、查任务与状态 | [每日任务规则与索引](tasks/README.md) |
| 确定要做哪些功能、当前缺口和验收标准 | [产品功能清单](product/features.md) |
| 查已完成任务编号、剩余工作与证据 | [产品路线与任务进度](product/roadmap.md) |
| 查实现契约（事件、工具、审批、Skills、上下文、重试） | [事件协议](spec/runtime-events.md)、[工具契约](spec/tools.md)、[审批契约](spec/approval.md)、[Skills 契约](spec/skills.md)、[上下文契约](spec/context.md)、[重试策略](spec/retry.md) |
| 理解现有代码如何组织 | [项目架构](design/architecture.md) |
| 查设计选择及理由 | [决策记录](design/decisions.md) |
| 查公开任务成绩和产品问题 | [Day 4 公开评测](reports/day4-public-eval.md)、[Day 6 公开复验](reports/day6-public-eval.md) |
| 查看 Bash 对齐证据 | [01-A～01-J 映射](reports/20261113-bash-alignment.md) |
| 查看 Skills 首日证据 | [首日交付报告](reports/20261115-skills-first-day.md) |
| 回顾某一天做了什么 | [阶段历史](#3-阶段历史) |
| 查看开发规则 | [项目 README](../README.md)、[全局规则](../.AGENTS.md) |

## 3. 阶段历史

| 文档 | 内容 |
| --- | --- |
| [Day 1](history/archive/day01-log.md) | 工程分层与本地工具 |
| [Day 2](history/archive/day02-log.md) | 模型流适配与最小 Agent 闭环 |
| [Day 3](history/archive/day03-log.md) | 上下文预算、摘要与会话恢复 |
| [Day 4](history/archive/day04-log.md) | 评测闭环、公开子集与阶段收尾 |
| [Day 4 开工交接](history/archive/day04-handoff.md) | Day 3 结束时的交接快照 |
| [Day 5 开工交接](history/archive/day05-handoff.md) | Day 4 完成后的背景、代码边界与 Day 5 范围 |
| [Day 5](history/archive/day05-log.md) | 交互终端、会话和中止验收 |
| [Day 6](history/archive/day06-log.md) | write、Bash、项目上下文与搜索工具 |
| [Day 6 开工交接](history/archive/day06-handoff.md) | 当时的工作区快照与接续顺序 |
| [Day 7](history/archive/day07-log.md) | 会话管理、临时会话与运行控制 |
| [Day 7 结束交接](history/archive/day07-handoff.md) | 当时的环境与后续范围 |
| [Day 8](history/archive/day08-log.md) | 消息编辑、分叉摘要、节点导航、诊断与自主审批 |
| [2026-11-10 交接](history/archive/day08-20261110-handoff.md) | 接续 11-10 计划、未提交范围及代码/验收入口 |
| [Day 9](history/archive/day09-log.md) | 模型切换、指标、通用接口、代理排障及提前排期 |
| [Day 9 收尾交接](history/archive/day09-handoff.md) | 11-10 实际 Git/环境、独立改动、未覆盖项与 11-11 接续 |
| [Day 10](history/archive/day10-log.md) | 输出/缩略、菜单、两模型复验、审批简写与综合验收 |
| [Day 10 交接](history/archive/day10-handoff.md) | 414db49 实际基线、独立改动、证据/未覆盖及 11-12 接续 |

历史文件中的“当前”“待实现”、提交授权、测试数量及旧路径都对应记录发生时。它们用于追溯，不能覆盖用户后续要求、当前全局规则与产品计划。

交接快照按规则只作本地记录、不随仓库提交，因此上表中交接链接在仓库视图里可能无法解析；阶段记录与评测报告随仓库保存。

## 4. 目录

```text
docs/
├── README.md
├── product/              # 活文档：产品定义
│   ├── features.md         功能、状态、优先级、验收标准、已知限制
│   ├── roadmap.md          任务编号与证据
│   └── manual.md           用户操作说明
├── spec/                 # 活文档：实现契约
│   ├── runtime-events.md   运行事件协议
│   ├── tools.md            工具参数、输出、日志与进程
│   ├── approval.md         审批绑定与决定
│   ├── skills.md           Skills 格式、发现、信任与读取
│   ├── context.md          提示、预算、摘要与压缩
│   └── retry.md            模型请求重试
├── design/               # 活文档：结构与取舍
│   ├── architecture.md     当前模块、依赖、入口
│   ├── decisions.md        决策记录（只追加，可带决策日期）
│   └── runtime-events.md   迁移存根，内容见 spec/
├── tasks/                # 快照：每日台账（本地记录，不入库）
│   └── README.md
├── history/              # 快照：阶段记录与交接
│   ├── log-YYYYMMDD-<topic>.md
│   ├── handoff-YYYYMMDD-<topic>.md
│   └── archive/            2026-11-21 之前的记录，只读
└── reports/              # 快照：验收与评测
    ├── day4-public-eval.md
    ├── day6-public-eval.md
    ├── 20261113-bash-alignment.md
    └── 20261115-skills-first-day.md
```

## 5. 维护约定

- 文档新增、移动或改名时，同步更新本页索引、正文相对链接、项目 README 与全局规则中的入口。
- 活文档不写日期；需要记录“哪天做了什么”时写进当天台账，不写进 product/spec/design。
- 决策记录只追加：改变旧决定时新增一条并注明取代关系，不改写原文。
- 审核与提交登记写进 `tasks/`；历史快照保持当时结论。
