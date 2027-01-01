# 外部任务与模型接入核对表

[评测提案](../agent-evaluation.md)的选集依据。下列信息沿用独立分支于 2026-12-22（北京时间）记录的查阅结果。实施前须重新核验版本、可用性和使用条件。页面、数据卡和仓库能说明协议，不能保证当前账号有权拉取每层镜像、调用模型或公开轨迹。本次没有下载题库、登录服务、跑榜或上传。实施时按批次记录查阅时间、许可快照、实际解析结果和失败项。链接中的 main 和 latest 只用于发现。

## Terminal-Bench 4.1

- [版本目录](https://www.tbench.ai/benchmarks)和[发布说明](https://www.tbench.ai/news/terminal-bench-4-1)给出 4.1 的验证器修订。固定 [v4.1.0](https://github.com/harbor-framework/terminal-bench/releases/tag/v4.1.0) 和 [Harbor Hub 修订 5](https://hub.harborframework.com/datasets/terminal-bench/terminal-bench/5)，页面标示 66 题。通过 `harbor download terminal-bench/terminal-bench@5` 下载到专用缓存。核对版本名 `terminal-bench/terminal-bench@4.1.0` 与 `@5` 解析到同一任务清单和校验值，有差异就暂停。不要混入 4.0 的历史重判成绩。
- [官方运行示例](https://www.tbench.ai/run)用 uv 安装 `harbor[modal]`，经 Harbor 按数据集 ID 取任务，选择 Modal、Agent、模型及 `-k 5`。这是参考运行参数，提交前另核对当期榜单准入、重试与聚合规则。锁 Harbor 和适配器版本，保留每题原始 reward、错误、资源限制、提交物与验证器版本。尊重任务独立验证环境，禁止在被测容器内自行写分。
- [Hub 运行说明](https://hub.harborframework.com/orgs/terminal-bench/datasets/terminal-bench/5/readme)列出 GPU 和多容器任务，需相应沙箱、可用配额、镜像访问及对应账户。逐题读资源声明、镜像架构、网络和超时，确认本地后端是否支持所需验证器。只跑能在 CPU 上执行的题、裁剪网络或另设时限，都标作内部子集。不能把模拟器的耗时与原生机器合并。
- [仓库](https://github.com/harbor-framework/terminal-bench)标 Apache-2.0，另查固定 tag、题目素材与第三方镜像条款。官网明确题库不得进入训练语料，禁入微调、共享记忆与训练日志。无法确认模型服务数据保留用途时先停发题面。
- [Challenges](https://github.com/harbor-framework/terminal-bench-challenges)是独立的高消耗、程序判定长任务候选。先按单题锁提交、依赖、许可、检查点和终止上限，未确认可运行或授权时改用自建长任务。与 4.1 分开归档。

## SWE-bench Live

- [官网](https://swe-bench-live.github.io/)区分 Python 动态 test 与冻结的 lite、verified，另有 MultiLang 和 Windows。优先 [SWE-bench-Live/SWE-bench-Live](https://huggingface.co/datasets/SWE-bench-Live/SWE-bench-Live) 的 Python test，执行前固定 Hugging Face 数据提交、split、实例 ID 和日期边界。需长期回归时可另开 lite 队列。Live 的 verified 与经典 SWE-bench Verified 是不同数据。查阅时榜单表格返回加载错误，不能据此推断题库失效。
- 按 [Microsoft 仓库](https://github.com/microsoft/SWE-bench-Live)准备 Git、Python 3.12、Docker，递归取仓库和子模块，在独立环境安装根包及 launch。按[评测说明](https://github.com/microsoft/SWE-bench-Live/blob/main/evaluation/README.md)拉 Docker Hub 实例镜像，Linux 默认命名含 x86_64。用 `python -m evaluation.evaluation` 指定本地冻结数据、linux、独立输出路径，先以 `--patch_dir gold` 分三次在干净实例检查参考解，内部集仅纳入三次全过且空补丁未解决者。公开原始数、各次结果和有效分母。镜像丢失或测试漂移单列。
- 运行时只给 problem_statement 和实例镜像。除全套或仓库通用说明外禁用题目特制提示，禁止 hint、未来提交、PR、参考补丁、测试补丁、判分结果回流。结束后从 /testbed 实际仓库按官方格式提取预测 diff，检查新增文件是否纳入，在新实例用预测目录替代 gold，记录官方 resolved 及失败转通过、原通过保持情况。
- 仓库和 Python 数据卡标 MIT，另核对来源仓库与镜像许可。[提交说明](https://github.com/swe-bench-live/submission)要求预测、结果及完整交互轨迹；组织政策禁止全量分享时说明允许至少 10 份代表性样本。隐私、样本数或授权不满足就保留内部结果，不擅自上传或删节后称合规。

## SWE-rebench

- [官网](https://swe-rebench.com/)已预告预计最后一次榜单更新，不能依赖持续新增。[方法页](https://swe-rebench.com/about)说明其标准化模型比较使用固定脚手架。三种 Agent 自跑只作内部框架比较。
- 选 [nebius/SWE-rebench-leaderboard 数据卡](https://huggingface.co/datasets/nebius/SWE-rebench-leaderboard/blob/main/README.md)的 default 配置、`2026_03` 月分区（卡片标 110 条），冻结 HF SHA、ID 列表与 created_at 原值，检查 UTC 三月半开区间，若与分区不符先解释并重定清单。直接取月分区，不与 test 拼接。逐题从 docker_image 拉预构建镜像，锁定 [SWE-bench fork](https://github.com/SWE-rebench/SWE-bench-fork) 提交，按其 `python -m swebench.harness.run_evaluation` 入口选择预构建命名空间 swerebench，先以 gold 校准，再用预测文件重判。核验实际实例 ID 和镜像对应月分区，不默认执行全部 test。预构建不可用才隔离重建并另标本地版本。按 CC BY 4.0 保留署名、来源、[许可](https://creativecommons.org/licenses/by/4.0/)和变更说明，逐项查 license_name。
- fork 的通用环境建议为 x86_64、至少 120 GB 可用盘、16 GB 内存和 8 核，不能据此保证整月镜像放得下。ARM 置空 namespace 走本地构建时需核对 install_config 和架构依赖，单列结果。两个 HF 数据集的元数据 API 本次均未能直接读取，实际 revision 和镜像 digest 尚待锁定。
- 数据卡另指向 2026 年 7 月 Harbor 分区，本次无法经网页工具核实该入口，未选用。[V2 集合](https://huggingface.co/collections/nebius/swe-rebench-v2)与既有榜单月分区分开。若三月分区不可用，预先改定另一整月、重做许可与正负校验、另起批次。时间切片仅固定暴露窗口，不能证明模型从未见过题目。

## 回归与模型

- [Aider Polyglot](https://github.com/Aider-AI/polyglot-benchmark)沿用仓库[五题与来源清单](../../../evals/tasks/aider-python/README.md)，保留 [Exercism MIT 声明](../../../evals/fixtures/aider-python/LICENSE)，无需重新拉题。小型练习用于快速发现回归。[Verified](https://www.swebench.com/verified.html) 与 [Pro](https://huggingface.co/datasets/ScaleAI/SWE-bench_Pro)只作历史参照，本计划不取数、不推定其版本或使用权。
- [DeepSeek API](https://api-docs.deepseek.com/)核对时将 `deepseek-flash` 指向 V4.1-Flash-1214，兼容 OpenAI 接口。仓库[离线计量](../../../src/agent_ai/tokenization.py)与[历史基线](../../../evals/token_baseline.py)使用 `DeepSeek-V4.1-Flash`。自有网关标签、官方别名、实际模型快照和分词模板分别记录，不能用字符串相似性证明等价。
- [Pi 模型配置](https://docs.earendil.com/pi/latest/models)可用 models.json 设兼容端点，[OpenCode 提供方配置](https://opencode.ai/docs/providers/)可配置端点和模型。文档仅证明有配置入口。实际选定的 Pi Coding Agent 发行包、OpenCode 版本及 [Li 配置](../../../src/coding_agent/host/config.py)需按主协议逐一探测。产品路线里的本地定制 Pi 不自动等同公开发行包。
