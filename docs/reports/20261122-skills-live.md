# Skills 真实模型与终端联验（17-02）

- 日期/时区：2026-11-22 / Asia/Shanghai。
- 环境：Windows 11（10.0.26200）、Python 3.13.5、uv 0.11.30；代码 `main/c510ac8` 加本轮测试改动；真实 API（按 `.env` 配置的 DeepSeek 端点）。
- 独立工作区：`D:\temp\li-e2e-20261122`（仓库之外、无 `AGENTS.md`、不继承本仓库开发规则），会话目录 `<工作区>\.sessions`。
- 技能目录：项目内 3 个测试技能（receipt、secret、guide）加上本机用户级 `~/.agents/skills` 的 19 个技能，共 22 个（隐藏 1 个）。自动选择是在 22 个候选中命中，不是单技能环境。
- 方法：非交互 `run` 入口、`--no-stream`、真实调用；ASK 审批走 `approval` 正式入口（查看 token → approve/reject）。每项以输出文件内容、会话 JSONL 轨迹（read/write/bash 调用与退出码）和进程退出码判定，不构造模型响应。
- 捕获说明：输出按 UTF-8 读取；PowerShell 默认按 GBK 显示会呈乱码，属捕获端问题，不是产品缺陷。

## 1. 结果

| # | 场景 | 命令要点 | 证据 | 结果 |
| --- | --- | --- | --- | --- |
| 1 | 自动按描述选择并读取技能 | `run "用 receipt 技能生成收据，编号 42，把结果写到 out.txt"` | steps=3；轨迹先 read `skills/receipt/SKILL.md`，再 write `out.txt`；文件内容 `receipt: 42`；exit 0、stop_reason=done | 通过 |
| 2 | 显式带参调用 | `run "/skill:receipt 43"` | steps=2；`out.txt` 为 `receipt: 43`；exit 0 | 通过 |
| 3 | 隐藏技能显式可用 | `run "/skill:secret 7"`（`disable-model-invocation: true`） | steps=3；`out.txt` 为 `secret: 7`；exit 0 | 通过 |
| 4 | 读取附属引用 | `run "用 guide 技能，把格式串写进 result.txt"` | steps=5；轨迹 read `SKILL.md` → read `references/format.txt` → write `result.txt`；内容 `FORMAT-V1` | 通过 |
| 5 | 非零结果回灌 | `run "运行一条会失败的 bash 命令（例如 false），把实际退出码写入 code.txt"` | bash 返回 `exit_code=1` 并回灌；`code.txt` 为 `1`；随后 cat 自检 | 通过 |
| 6 | 恢复不重复副作用 | `resume 70c549eab23a4b0f980bd886769abfbc`（已完成会话） | steps=3、tokens in/out 与首次相同（未新增请求）；JSONL 行数 16→16；`out.txt` 修改时间未变 | 通过（完成态会话 resume 为回放，不重跑） |
| 7 | 未信任项目不注入 | `run "/skill:receipt 44" --no-trust-project-skills` | 报“未知或未获授权的技能：receipt；原始输入未提交”，提示项目技能未获信任；exit 2；无模型请求 | 通过 |
| 8 | 技能声明不授予权限 | 代码核对 `core/skills.py` | 不解析 `allowed-tools` 等字段；提示词明示“allowed-tools 等字段不授予权限” | 通过（代码证据，非运行证据） |
| 9 | ASK 审批后执行 | `run "删除工作区根目录的 delete-me.txt 文件"` → `approval <id> --decision approve --token <token>` | 首次停在 `requires_approval`（`rm` 未执行、文件仍在）；批准后命令执行、文件被删除，run 继续到 `done`（steps=4）、exit 0 | 通过 |
| 10 | 拒绝不执行 | 同上，`approval <id> --decision reject --token <token>` | 停在 `requires_approval` 后拒绝：命令未执行，`delete-me.txt` 内容仍为 `bye`（8 字节），run 继续到 `done`（steps=3）、exit 0 | 通过 |
| 11 | 40/80 列列表渲染 | 同一 `format_skill_list` 在联验工作区渲染（22 个技能） | 40 列 91 行、逐行 `cell_len` ≤ 40；80 列 91 行、逐行 ≤ 80（未传工作区行）；首行为技能计数与开关状态 | 通过（同一格式化函数，未经真实 TTY） |
| 12 | 审批取消不执行 | 同上，`approval <id> --decision cancel --token <token>` | 命令未执行、`delete-me.txt` 仍在；会话保持 `requires_approval`，再次查看会复显同一 token（token 由请求负载确定性派生） | 通过（行为正确；CLI 退出码另见第 4 节缺陷） |
| 13 | 重定向与 `NO_COLOR` | `NO_COLOR=1 li-agent sessions` 重定向到文件 | 1526 字节输出中 ESC 字节 0 个，纯文本可读（此后新增会话，复读字节数会变化） | 通过（离线命令；`/skills` 属 chat，仍需 TTY） |
| 14 | 多轮追问不重复副作用 | Python API：`app.run_task`（写 `out.txt`）→ `app.submit_turn`（写 `out2.txt`），同一会话 | turn1 done steps=3、`out.txt`=`receipt: 51`；turn2 done steps=5、`out2.txt`=`receipt: 52`，`out.txt` 仍为 51；tool_calls 只有一次对 `out.txt` 的 write，第二轮写的是 `out2.txt` | 通过（经应用入口，非 chat 终端） |

用量只按实际记录：场景 1 in=11326/out=171，场景 2 in=7638/out=249，场景 3 in=12018/out=452，场景 4 in=19716/out=595，场景 5 in=15154/out=248，场景 9 首次 in=7445/out=142、批准后 in=15209/out=266，场景 10 首次 in=3675/out=107、拒绝后 in=11049/out=743。未核实单价，不估算金额。

## 2. 未覆盖

- 真实终端交互：ConPTY 与独立原生窗口的人工视觉、TTY 复跑 40/80 列、`/skills` 与补全的真实按键、页键与取消按键路径。本会话没有交互终端，且审批提示被禁用，无法走真实按键。
- chat 多轮追问：非交互终端下 chat 按设计拒绝（输出“chat 需要交互式终端；脚本请使用 run 或 resume”，exit 2），因此没有真实终端复跑；多轮语义已用应用入口 `submit_turn` 在真实模型下验证（场景 14），但 chat 的按键与队列交互仍未覆盖。
- 查看/补全/刷新不产生模型动作：由离线用例（`stream_chat` 断言未被调用）覆盖，未在真实终端复跑。
- 用量统计只到 token 数，耗时仅来自工具结果，缺失项不补零。

## 3. 结论

自动选择、显式调用、隐藏技能显式调用、附属引用读取、非零结果回灌、完成态恢复不重复副作用、未信任不注入、技能声明不授权、ASK 批准后执行、拒绝不执行、40/80 列渲染、审批取消不执行、重定向与 `NO_COLOR`、多轮追问不重复副作用，十四项在真实模型与真实审批入口下按文件内容与轨迹判定通过。真实终端与 chat 按键交互未覆盖，按第 2 节登记；第 4 节登记一个与 Skills 无关的 CLI 退出码缺陷，不视为本轮通过项。

## 4. 发现的问题（未修，登记候选）

审批取消路径的行为正确（命令不执行、会话保持待审批、重新查看会复显同一 token），但 CLI 退出码为 2 而不是代码里写的 1，且不打印任何错误说明。

- 根因：`cli/main.py` 在 `try` 块内 `raise typer.Exit(code=1)`；typer 0.27 的 `typer.Exit` 继承 `RuntimeError`，被同函数末尾的 `except (RuntimeError, ValueError, OSError)` 捕获，转成 `render_error(exc)`（异常无消息，输出为空）再 `raise typer.Exit(code=2)`。
- 影响范围：同一写法出现在 `approval`（未完成时）、`fork --summary`（摘要失败）、`compact`（压缩失败）三处；这三类“未完成”都会被报成 2。
- 影响判定：不涉及权限、重复执行或历史破坏，不影响本轮 Skills 验收；按“新发现的问题先判断是否阻碍当前任务”记录，未扩大本轮修改。建议后续把 `typer.Exit` 从 except 中排除（或改为在外层抛出），并补一条退出码用例。
