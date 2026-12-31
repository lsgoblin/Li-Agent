# 三层架构与插件化重构基线

2027-01-01 · `codex/refactor-harness` · `7a83d18ddb530c9c421e340a6652d93a868f90cb`

[目标设计](../design/harness-refactor.md) · [服务契约草案](../design/plugin-services.md) · [迁移计划](../product/roadmap.md#harness-refactor)

此记录用于对照重构前的行为。工作树与本地 `main` 从同一个提交开始。验证期间未修改源码、测试、依赖锁或评测样例。原工作树中尚未提交的文档调整、DSH 工具、凭据与会话没有带入。

<a id="branches"></a>
## 1. 分支覆盖范围

| 核对位置 | 涵盖内容 | 与重构的关系 |
| --- | --- | --- |
| `7a83d18` | 三包、现有插件与预设、单层委派和子角色、项目笔记工具、五模块设计 | 本报告与所有测试数字的基线 |
| `codex/features-integration` 的 `1afbf7a` | 相对基线多 16 个提交，26 个源码文件和 20 个测试文件存在差异 | 包含前台只读任务组、项目记忆管理和知识库。未合入本工作树 |
| [工作流](../design/workflow.md)与[调度](../design/scheduler.md) | 设计与验收提案 | 未作为可执行功能纳入基线 |

以下提交仅用于定位集成分支上的差异。迁移共享入口前，分别核对这些行为，避免修改通用装配时丢失已有分支中的检查。

| 差异 | 核对位置 | 迁移需要保留的行为 |
| --- | --- | --- |
| 只读任务组 | `e01f213`，`app.py` 与 `features/agents/` | 成员与原轮绑定、受限并发、取消、额度归还和有序交付 |
| 记忆 | `2daecec` 与 `f6e1bb3`，`builtin/memory/`、`harness/runner.py` | 等待额度后、适配器接触正文前再次确认记忆有效。仅在请求准备时检查会留下撤权窗口 |
| 知识库 | `26fb383` 与 `f6e1bb3`，`harness/knowledge_sources.py`、`cli/knowledge.py` | 本地检索、单次授权问答和普通对话的内容边界，来源失效时拒绝发送 |

可在保留这些 Git 对象的本地仓库中复查差异与集成分支的联合验收。其他分支的测试结果不计入下表。

```bash
git rev-list --left-right --count 7a83d18...1afbf7a
git diff --stat 7a83d18..1afbf7a -- src tests
git show 1afbf7a:docs/history/log-20270101-features-integration.md
```

<a id="results"></a>
## 2. 测试结果

环境为 macOS 27.0 arm64、Python 3.12.16、uv 0.13.13、Li-Agent 0.1.0b1。CLI 版本检查通过，三个源码包均从新工作树的 `src/` 导入。使用独立虚拟环境和临时用户目录，未提供真实 API 凭据。

| 验证范围 | 通过 | 跳过 | 失败 | 耗时 |
| --- | ---: | ---: | ---: | ---: |
| 首次全量收集 1,997 项 | 1,892 | 105 | 0 | 343.32 秒 |
| 单独复测被跳过的 Chromium 用例 | 13 | 0 | 0 | 13.65 秒 |

首轮隔离的用户目录看不到已有的 Chromium 缓存。复测只指定本机 Playwright 浏览器目录，沿用临时用户目录并运行[浏览器测试](../../tests/coding_agent/web/test_browser.py)。按 JUnit 的 `classname` 和 `name` 比对，复测 13 项与首轮因 Chromium 跳过的集合完全一致。

**两次运行去重后，1,905 项有通过记录，92 项仍未覆盖。** 其中 68 项需要真实 API，12 项依赖 Windows 或 WSL，7 项依赖 Linux 或 Bubblewrap，5 项缺少分词资源。这里没有对真实任务成功率、模型成本或重构后的表现作出判断。

首轮中，架构检查 9 项、通用运行时 40 项、Harness 47 项均通过。插件运行时 153 项通过、1 项跳过。这些是全量测试的子集。

## 3. 如何复现

在基线工作树中运行。先确认根目录没有 `.env`，因为测试夹具会尝试读取它。以下命令采用本机已有的 uv 缓存，适用于 macOS 及兼容的 shell。首次执行产生的 JUnit 文件保存在本地忽略目录 `output/20270101-refactor/`，复现时另用临时目录。

```bash
test ! -e .env || exit 1
env -u VIRTUAL_ENV UV_PROJECT_ENVIRONMENT="$PWD/.venv" uv sync --locked --all-extras --python 3.12 --offline
scratch="$(mktemp -d /tmp/li-r.XXXXXXXX)"
mkdir -p "$scratch/home" "$scratch/t"
env -i PATH="$PWD/.venv/bin:$PATH" VIRTUAL_ENV="$PWD/.venv" \
  HOME="$scratch/home" TMPDIR="$scratch/t" USER="$(id -un)" \
  SHELL=/bin/zsh LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8 COLUMNS=200 LINES=50 \
  .venv/bin/python -m pytest -q --tb=short --junitxml="$scratch/baseline.xml"
```

若本机已安装对应 Chromium，可单独验证浏览器。命令只向测试进程提供浏览器缓存位置。

```bash
web="$(mktemp -d /tmp/li-r-web.XXXXXXXX)"
mkdir -p "$web/home" "$web/t"
env -i PATH="$PWD/.venv/bin:$PATH" VIRTUAL_ENV="$PWD/.venv" \
  HOME="$web/home" TMPDIR="$web/t" USER="$(id -un)" \
  SHELL=/bin/zsh LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8 COLUMNS=200 LINES=50 \
  PLAYWRIGHT_BROWSERS_PATH="$HOME/Library/Caches/ms-playwright" \
  .venv/bin/python -m pytest -q --tb=short --junitxml="$web/browser.xml" \
  tests/coding_agent/web/test_browser.py
```

后续验证使用同一份测试清单比对新增失败、跳过原因和覆盖变化。基线未运行真实模型，也没有执行新旧实现的双向日志兼容测试。新功能仍需按[迁移计划](../product/roadmap.md#harness-refactor)补充对应证据。
