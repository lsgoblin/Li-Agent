# 前台只读任务组、项目记忆与知识库联合验收

2027-01-01 · 本地 `codex/features-integration` · macOS · Python 3.12.16

从[第一批联调](log-20261231-features-integration.md)的共同基线 `7a83d18` 接续。三条功能分支分别审核，按功能、测试和设计提交。集成分支保留每次合入的两个父提交。未合入主线，未推送。

| 任务 | 功能 / 测试 / 设计提交 | 合入提交 | 独立复审的离线结果 |
| --- | --- | --- | --- |
| MEM-01.1、MEM-01.2 | `fdc7116` / `d181145` / `6e7462e` | `2daecec` | 136 通过 |
| KB-01.1、KB-01.2 | `ec8dfff` / `ee806c8` / `bfaa18f` | `26fb383` | 197 通过、3 跳过 |
| LOCAL-02.4 前台只读组 | `5fa1395` / `2ca24e2` / `e2f4c01` | `e01f213` | 409 通过、9 跳过 |

公共入口和测试分别为 `f6e1bb3`、`cc0161d`。Agents 最后合入，Git 自动合并了 Chat、运行时输入和内置命令表。三条分支的最终提交均为 `5e66921` 的祖先。各次验证覆盖有重合，不合计。

## 复审过程

- 任务组首次复核在内存和磁盘上复现独立追问误拒绝。[FIX-167](../fix/README.md#fix-167) 修订后分别核对直接追问、父级续聊后再独立追问，原有组证据和父级记录保持不变。
- 知识库首次审核的两个扫描竞态用例和一个环境凭据用例均先失败。修订后复核 [FIX-168](../fix/README.md#fix-168) 和 [FIX-169](../fix/README.md#fix-169)。故障注入在本机适配器处截断，未向服务商发送测试凭据。
- 公共入口首次在记录请求后删除笔记的用例失败。发送前复核覆盖额度等待之后的时序，见 [FIX-170](../fix/README.md#fix-170)。空闲时多行排队及查看配置三项先失败，修订后公共命令与架构 19 通过、1 项真实用例离线跳过，见 [FIX-171](../fix/README.md#fix-171) 和 [FIX-172](../fix/README.md#fix-172)。

## 合入后真实 API

验收提交 `5e669214be727595dc365356464cd39f2d561998`。独立用户目录、临时项目和会话，实际调用配置的模型，测试只使用合成内容。预选 9 项，9 通过、0 失败、0 跳过。各项检查宿主状态、请求、文件或内容标记，不要求模型自评。

| 入口 | 项数 | 核对结果 |
| --- | ---: | --- |
| [同一父会话联合用例](../../tests/coding_agent/test_features_integration_live.py) | 1 | 确认项目记忆，在本地建库并单次授权问答，启动两个只读任务，再让父模型复述记忆标记。问答 1、组员 4、父模型 1，6 次 HTTP 200。委派与读取各 2 次，最终并发占用为零。 |
| [前台自动建议](../../tests/coding_agent/test_project_commands.py) | 1 | 本地检索标记未进入普通请求及持久对话。拒绝候选后记忆为空。 |
| [组派发与停止](../../tests/coding_agent/test_agents_live.py) | 2 | 两个角色首次请求在途时间重叠约 37 毫秒。重开后无重复交付。整停场景已有两次请求，排队成员未发出请求。 |
| [记忆生命周期](../../tests/coding_agent/features/memory/test_live.py) | 1 | 8 次请求覆盖自动建议、拒绝、确认、替换、跨项目隔离、撤权和遗忘。自动提取未增加请求。 |
| [引用与在途失效](../../tests/coding_agent/features/knowledge/test_live.py) | 2 | 两项事实与 `docs/release.md:1-4` 均匹配。在途替换文件后回答及引用未显示。每项请求一次、未调用工具。 |
| [原 Chat 接续与中止](../../tests/coding_agent/test_chat.py) | 2 | 真实文件编辑、追问、重开、取消模型流和指定 Bash 任务后继续输入。 |

联合用例在 HTTP 发送前核对请求组成。授权问答不含记忆标记、工具或源文件名。两个子会话拿不到记忆和知识库原文标记。重开后核对两个子会话各自实际读取的文件、结果顺序、父会话中的两项结果及项目测试标签，合成文件内容不变。

可用下列命令在具备模型配置的独立环境中复验。仅将 API 配置传给测试进程，避免把用户目录和实际项目用作测试输入。

```sh
uv run --frozen --all-extras python -m pytest -q -rs --show-capture=no \
  tests/coding_agent/test_features_integration_live.py \
  tests/coding_agent/test_project_commands.py::test_live_chat_keeps_local_search_out_of_memory_proposal \
  tests/coding_agent/test_agents_live.py \
  tests/coding_agent/features/memory/test_live.py \
  tests/coding_agent/features/knowledge/test_live.py \
  tests/coding_agent/test_chat.py::test_live_chat_follows_up_and_reopens \
  tests/coding_agent/test_chat.py::test_live_chat_interrupts_model_and_bash_then_returns_to_input
```

## 离线检查

全仓在集成工作树使用锁定依赖、临时 HOME 和 240 列环境运行，未注入 API 配置。首次 2063 通过、5 失败、112 跳过。评测子进程的 PATH 缺少虚拟环境，Bash 调用 `python` 时返回 127，导致独立验证和超时检查失败。未改测试或实现。修正 PATH 后，`tests/evals/test_public_subset.py` 和 `tests/evals/test_runner.py` 复验 14 通过、2 跳过。

```sh
uv sync --frozen --all-extras
env -i PATH="$PWD/.venv/bin:$PATH" LANG=en_US.UTF-8 COLUMNS=240 HOME="$(mktemp -d)" \
  PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q --tb=short -rsf
```

隔离 HOME 不包含本机浏览器缓存。单独指定已有 Chromium 缓存路径后，[本地浏览器测试](../../tests/coding_agent/web/test_browser.py) 13 项通过。末次分组运行使用相同缓存，已包含这些用例。

修正 PATH 后的第二次全仓运行有 2067 通过、1 失败、112 跳过。全屏 Chat 模拟工具中断后，等待 `/exit` 超时。单文件复跑 5 通过、1 失败。按单个用例在两份副本中分别启动 6 次均通过。独立审核者进一步在 `7a83d18` 与 `5e66921` 的隔离副本中重复原用例，两份副本均前 25 次通过、第 26 次在相同位置超时。已登记为既有问题 [FIX-173](../fix/README.md#fix-173)，未更改测试、超时或运行时行为。

最终对同一提交的 180 份测试文件按 pytest 默认收集顺序分为 5 组，使用独立临时 HOME 与 TMPDIR、禁用 pytest 缓存并指定本机 Chromium 缓存。全部 2180 项各运行一次，**2081 通过、0 失败、99 跳过**。跳过原因包括 75 项需要服务配置、19 项平台限制、5 项缺少可选分词文件。真实 API 结果与离线结果分开计数。分组通过不表示间歇性超时已修复。

| 收集顺序中的文件序号 | 收集 | 通过 | 跳过 |
| --- | ---: | ---: | ---: |
| 1～47 | 636 | 626 | 10 |
| 48～72 | 406 | 385 | 21 |
| 73～109 | 492 | 460 | 32 |
| 110～157 | 467 | 435 | 32 |
| 158～180 | 179 | 175 | 4 |

80 列下单独复验 [Chat 项目命令](../../tests/coding_agent/test_project_commands.py) 与 [任务组终端交互](../../tests/coding_agent/features/agents/test_chat.py)，12 通过、1 项真实 API 离线跳过。该真实用例已在[真实 API 验收](#合入后真实-api)中单独执行。

## 适用范围

普通 Chat 的同会话用例使用脚本输入和真实模型。全屏 Chat 使用终端输入与输出夹具验证命令行为。未在 Linux、Windows、其他模型协议或原生终端分别完成联合验收。未验证服务商侧停止确认。非交互委派、后台调度和并行写入未交付。窄终端下旧插件诊断的换行断言见主工作树 FIX-166。
