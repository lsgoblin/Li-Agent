# Aider Polyglot Python 选定子集复验

日期为 2026-11-06。沿用 Day 4 固定的五道题、原始题面、每题 20 步和 300 秒上限，独立验证上限为 30 秒。运行代码提交为 `c7e8d6d`。

## 运行配置

- 使用当前 .env 配置的模型 `DeepSeek-V4.1-Flash` 和中转站。首次评测进程显式使用 .env 中的端点、模型和密钥；第二次清除继承的旧密钥，再由标准配置读取 .env。
- 总预算 40,000，输出上限 4,000，安全余量 4,000，输入粗估预算 32,000，自动摘要开启。
- 可选 grep / find / ls 关闭，使用默认四项工具。此前该可选工具集已有专项验收记录。
- 原始 fixture 在运行前后按 manifest 检查 LF 归一化 SHA-256，全部一致。每题使用独立副本，独立验证读取原始测试。
- 评测工作区位于本仓库内，项目规则发现会加载仓库根目录的 .AGENTS.md。

## 首次运行

| 任务 | 模型阶段 | 请求步数 | 独立验证 |
| --- | --- | ---: | --- |
| transpose | model_error:PermissionDeniedError | 1 | 0/12 |
| phone-number | model_error:PermissionDeniedError | 1 | 0/21 |
| wordy | model_error:PermissionDeniedError | 1 | 0/25 |
| simple-linked-list | model_error:PermissionDeniedError | 1 | 0/20 |
| rest-api | model_error:PermissionDeniedError | 1 | 0/9 |

完整运行结果为 0/5，全部任务的平均请求步数为 1。五次均在首个模型请求时被拒绝，工作区骨架未被 Agent 修改。独立验证正常启动并运行全部 87 项原始测试，结果全部未通过。

runner 记录的已知输入和输出 token 均为 0，`metrics_complete=false`。这表示没有收到可统计的模型用量，计费量未知。

Day 4 基线为 3/5，模型为 `deepseek-flash`。本次模型配置不同，且模型访问在编程前失败，无法据此判断 Day 6 的工具修改改善或降低了任务表现。

## 对齐终端环境后的复验

用户提供了成功终端的启动方式。检查确认进程继承着与 .env 不同的旧密钥，Windows 系统代理指向 127.0.0.1:7897。此前只检查代理环境变量，漏掉了系统代理。首次评测已显式使用 .env 密钥，但仍经过代理。

按用户提供的方式，在评测子进程清除 DEEPSEEK_API_KEY，设置 NO_PROXY=agi.tongji.edu.cn，再从 .env 读取配置。连通性检查成功，随后从原始 fixture 重新复制工作区执行完整五题。

| 任务 | 运行结果 | 独立验证 | 步数 | 输入 token | 输出 token |
| --- | --- | --- | ---: | ---: | ---: |
| transpose | model_length | 0/12 | 3 | 10,716 | 4,167 |
| phone-number | done，通过 | 21/21 | 7 | 38,720 | 2,622 |
| wordy | done，通过 | 25/25 | 6 | 31,876 | 4,147 |
| simple-linked-list | done，通过 | 20/20 | 5 | 28,218 | 2,290 |
| rest-api | done，通过 | 9/9 | 8 | 49,233 | 5,483 |

任务通过率为 4/5（80%），独立测试通过 75/87。全部任务平均 5.8 步，平均输入 31,752.6、输出 3,741.8、总计 35,494.4 token。累计输入 158,763、输出 18,709，共 177,472 token，metrics_complete=true。统计包含失败任务及 API 已报告用量。

transpose 在第三次模型请求触发单次输出上限，未写入有效实现。本轮保留该失败，输出上限和任务预算沿用原值。每题累计输出统计包含多次请求。

五份工作区的测试副本均与原件一致，原始 fixture 哈希也保持一致。

## 与 Day 4 基线对照

| 指标 | Day 4 | 本次对齐环境后的复验 |
| --- | ---: | ---: |
| 任务通过 | 3/5 | 4/5 |
| 全部任务平均步数 | 10.2 | 5.8 |
| 全部任务平均已报告 token | 46,586.8 | 35,494.4 |
| bash 工具结果数 | 38 | 15 |
| bash 失败返回数 | 15 | 0 |

bash 失败返回按保存消息中的工具失败标记计数，包含审批拦截等原因。模型从 deepseek-flash 变为 DeepSeek-V4.1-Flash，系统提示和项目规则加载也已变化。这是两次运行的观察结果，无法把差异单独归因于某项工具修改。

## 证据和阶段状态

本地证据位于 `evals/results/run-5m3x77rs/`，包含 summary.json、run-config.json，以及每题的工作区、会话和 result.json。该目录被 Git 忽略。

对齐环境后的证据位于 `evals/results/run-8mjptvge/`，包含相同类型的产物。两轮均保留。

评测基础设施离线检查为 14 passed，2 deselected。手动 compact 的真实摘要及继续对话补验为 1 passed。Day 6 的功能开发、专项验证和固定公开子集复验已完成，公开子集保留一题输出上限失败。
