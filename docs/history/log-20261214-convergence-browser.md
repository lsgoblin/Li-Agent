# 重复验证提示与浏览器交互验收

2026-12-14 · RUN-01.1 / RUN-01.2 · #18、#20

## #18 收敛提示

在编程应用层加入[增量记录](../../src/coding_agent/core/convergence.py)。通过环境变量 `AGENT_CONVERGENCE_HINTS=true` 开启。默认关闭。按最近用户要求重建记录，跟踪同范围同内容读取、可识别的独立测试命令、带结构化末行的脚本。主体写入或无法确定影响的操作清空重复计数，保留待复验失败项。仅对约定的 `.li-checks/` 直属 JS、Python 辅助脚本写入豁免。记录与待复验表各保留最多 64 项。

例如浏览器脚本在标准输出最后一行打印以下内容。脚本文件名和此前输出的截图路径可以变化。

```text
LI_CHECK {"item":"pause","source":"browser","condition":"desktop","result":"fail","digest":"locked"}
```

- item 为 1～64 位字母、数字、点、下划线或短横线。source 支持 browser、internal、synthetic、manual。result 取 pass 或 fail。条件用 condition 区分。标记整行最多 2048 字符，使用稳定的内容摘要或断言结果。脚本自行报告的信息只作提示依据，不作为可信验收凭据。
- 结果变化或出现新范围时重新计数。累计三次同一结论后，下一次正常请求最多附带一次提示。若输入预算不足则省略。未经识别的输出、截图路径本身或无写入时长都不能证明任务完成。未接入自动图像比较。
- 原有连续相同动作停止优先。默认连续三次完全相同的调用可能先触发停止。软提示主要覆盖交替读取和不同脚本返回相同标记的情况。

[离线回放](../../tests/coding_agent/test_convergence.py)覆盖改名脚本、读取交替、版本变更、失败复验、不同输入来源和条件、发送预算与停止保护。首次回放发现恢复后重复提示及交替读取连续提示，已按历史请求边界和同一批证据合并。

[真实 API](../../tests/coding_agent/test_convergence_live.py)使用临时只读资料。首次交叉检查模型提前交付正确总额，未达到提醒阈值。第二次明确末笔三次读取要求并将该用例的原有停止阈值设为 4，第 19 步收到一次提示并正常交付 16 批共 136 元。仅验证提示到达与交付，不能据此推算长编程任务节省的步数或成本。未做原 483 步任务同条件对照。

## #20 浏览器交互

[评测入口](../../evals/browser.cjs)只对[隔离网页](../../evals/fixtures/browser/index.html)开放回环 HTTP 服务。需要本机 Chrome、Node 和 playwright-core。可用临时依赖目录运行，示例为 macOS / Linux。

```sh
deps=$(mktemp -d)
npm install --prefix "$deps" playwright-core@1.62.1
NODE_PATH="$deps/node_modules" node evals/browser.cjs
```

每次运行在 evals/results/browser-时间戳 下按样本生成 report.json 和前后截图。退出码 0 表示正常样本通过且两个故障均按预期检出。失败、阻塞、辅助步骤分列，辅助步骤无法改写首次结论。浏览器无法锁定或原生解锁掩盖变体时套件不通过，需先排查环境。

| 本机 Chrome 159.0.8154.58 无头模式 | 实际结果 |
| --- | --- |
| 正常版 | 13 步通过。进入、移动、选槽、左右键、暂停、帮助与返回、恢复后移动、1280×720 缩至 960×540、刷新再进入，放置结果保留 |
| 断开鼠标绑定 | 左键移除失败，原色块保留。后续依赖步骤阻塞。单独调用内部编辑成功，原失败保留 |
| 暂停不解锁 | Esc 后暂停菜单出现且锁定仍在。记录失败后脚本显式解锁，帮助及后续操作通过，保留辅助标记 |

只验证本机 Chrome 下的夹具，未覆盖其他浏览器、人工原生 Esc 或原游戏工程。未向产品运行时加入浏览器权限。

## 回归

扩大回归首次 217 通过、9 失败。8 项路径折行，1 项子进程等待超时。将虚拟环境 bin 放在 PATH 首位并使用短临时目录和宽终端后 226 项通过。补充条件隔离与内部编辑对照后，浏览器套件再次通过，相关非 live 回归 224 项通过、3 项按名称排除。未运行全仓测试。

```sh
PATH="$PWD/.venv/bin:$PATH" COLUMNS=220 .venv/bin/python -m pytest --basetemp="$(mktemp -d /tmp/lcXXXXXX)/t" -q tests/agent_core tests/coding_agent/test_{app,config,convergence,diagnostics,approval,parallel_tools,tool_progress_retry,step_limit_chat,session,context}.py -k 'not live'
```
