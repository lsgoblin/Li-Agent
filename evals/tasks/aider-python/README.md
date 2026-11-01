# Aider Polyglot Python 选定子集

本组从公开的 [Aider Polyglot](https://github.com/Aider-AI/polyglot-benchmark) Python 题目中选取 5 条，用于观察当前自研 Agent 的读题、实现、执行测试和修正能力。题目在首次模型运行前固定，未按本 Agent 的成绩筛选。

上游固定提交：`7e0611e77b54e2dea774cdc0aa00cf9f7ed6144f`。来源、作者、文件哈希和测试数保存在 [manifest.json](manifest.json)，原件与许可位于 [fixtures/aider-python](../../fixtures/aider-python)。

| 任务 | 检查侧重点 | 原始测试数 |
| --- | --- | ---: |
| transpose | 不等长文本与空白边界 | 12 |
| phone-number | 输入清洗、校验顺序与异常信息 | 21 |
| wordy | 文本解析、计算顺序与错误分类 | 25 |
| simple-linked-list | 多方法协议、迭代与状态 | 20 |
| rest-api | JSON 接口与多对象状态更新 | 9 |
| 合计 | 5 条任务 | 87 |

## 复跑

在项目根目录使用已配置的真实模型执行：

```powershell
uv sync --extra dev
uv run python -m evals.runner --tasks evals/tasks/aider-python --list
uv run python -m evals.runner --tasks evals/tasks/aider-python
# 单条重跑时保留原始整体成绩，另存一次新运行：
uv run python -m evals.runner --tasks evals/tasks/aider-python --only aider-python-wordy
```

默认任务目录仍保留原来的求和 smoke task。本组通过 `--tasks` 显式选择，避免混算本地题和公开题。复跑不需要下载上游仓库，也不需要安装 Aider 或 Docker。

每题单次 Agent 轨迹，最多 20 步、300 秒；独立验证最多 30 秒。使用当前应用模型和上下文配置。Agent 可以读取复制出的原始测试并调试；最终判定重新加载原 fixture 中的测试，校验原件哈希、测试数量，并拒绝跳过测试。骨架和测试没有改写，也没有增加针对当前模型的提示或参考答案。统一任务提示说明需要读题、保留接口、运行测试和使用标准库。

runner 将验证命令里的 `{eval_root}` 替换成 evals 的绝对目录，因此独立验证不依赖工作区内的脚本。原始测试不是秘密测试；这种机制防止误改测试影响判定，不是抵御恶意代码的沙箱。

报告名称固定为 **Aider Polyglot Python 选定子集结果**。这是 34 条 Python 题中的 5 条，采用本项目 Agent 和执行预算；不是完整 225 题成绩，也不是 Aider 官方运行协议下的成绩。5 条均保留在整体报告分母中，失败、超时、缺失用量按现有 runner 口径记录。

本组主要覆盖有原始骨架的功能实现，不覆盖真实大型仓库定位、跨文件重构、人工审批或连续追问。这些产品能力需要另外验收。
