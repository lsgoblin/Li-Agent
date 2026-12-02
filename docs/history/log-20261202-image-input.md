# 图片文件输入（MOD-05.1）

- 日期：2026-12-02 / Asia/Shanghai。关联任务：MOD-05.1（20261202-02）。基线：已审联合 tree `1161b9b51288f555c2e1d3dab9bb5bb167af0aab`；`main` 保持 `5098f64`。原始图片补丁（SHA `426a3687…c81033a5`，tree `cad134d2…`）保留作历史，本记录对应返修后的新补丁。
- 范围：只做 `run --image` 文件入口，不做 chat 粘贴或附加；图片以用户消息侧车字段 `images` 保存，`content` 仍是字符串，避免影响渲染、摘要、既有会话校验。发送阶段再转换为 OpenAI 兼容的 `image_url` content parts。
- 能力门控：新增 `Config.image_models` 与 `AGENT_IMAGE_MODELS` 白名单，`image_input_supported` 只在当前请求模型被显式列出时为真。`run` 在创建会话前拒绝，`submit_turn` 在写入新轮前复查，`_execute` 在发送前复查实际请求模型；能力不足时不请求模型、不改动已保存会话、不消费待提交输入，chat 保留用户刚输入的内容。纯查看、取消和无需模型的恢复不受影响。
- 预算返修：原实现把完整 `images.data`（base64）序列化进估算与摘要来源，导致普通图片在默认 32000 输入预算下被误判 `context_overflow`。返修后估算与摘要请求先经 `strip_image_payloads` 去掉 base64，只保留名称、MIME、字节数与 SHA-256；再按张数乘以本地保守常量 `IMAGE_TOKEN_ESTIMATE`（1600）计入同一有效输入预算，与文件字节/张数上限分开，不模拟任何提供方 tokenizer，也不把图片算成 0。`_prompt_digest` 与用量校准使用同一规范化，保持采样与比较一致。超预算错误与诊断会给出图片张数和可操作提示。
- 验证（Python 3.13.5，`PYTHONPATH=src`）：红阶段探针 `rework-evidence/probe_budget.py` 四例（单张 21KB、单张 64KB、3×21KB、10×21KB）全部 `context_overflow`、0 请求、0 图片分片；返修后四例全部 `done`、各 1 请求、图片分片数与张数一致。`tests/coding_agent/test_image_input.py` 24 通过，覆盖红→绿预算、多图、摘要去 base64、用量校准、resume/chat 换模型能力复查、未发送轮次不落盘、诊断提示、真实子进程默认预算下普通/多图到达本机回环。定向回归（图片、上下文、会话、CLI、JSONL、RPC、chat、resume、turns、诊断）229 通过 7 跳过；串行离线全量 800 通过 59 跳过。未调用任何外部模型。
- 限制：没有已确认可用的真实视觉模型，真实模型能否接受这些图片未验证；只用合成图片与本地假 SSE 回环。5 MiB 是本地文件校验上限，不代表任何模型的实际窗口或计费；白名单是显式声明而非能力探测。chat 粘贴/附加、图片缩放/尺寸处理未实现。
- 交付：相对 `1161b9b5` 的完整可重放补丁 `rework-evidence/20261202-02-image-rework.patch`，含代码、测试与文档；SHA-256、tree 与文件数登记在[当日台账](../tasks/20261202-tasks.md#20261202-02)。提交独立复审前未提交、未推送、未合并。契约见[上下文契约](../spec/context.md#输入预算)、[运行事件契约](../spec/runtime-events.md#会话日志与恢复边界)；操作见[产品说明书](../product/manual.md)。
