# 资源重载与终端定制

- 日期与时区：2026-12-02 / Asia/Shanghai。关联 20261202-04、EXT-04.1（承接 20261201-04）。
- 开工 14:54:37，完成 15:06:20。基线为本会话新隔离副本从本地 `5098f64` 重放已验收的 `20261202-01-joint.patch`（SHA `bf069fd1…d491884`，tree `1161b9b5…`）与 `20261202-02-image-input-rework.patch`（SHA `61409e30…383552`），核对功能树 `ea5b0cf3aa71503656d02ab9f71da3b2d91a64fa`。本任务补丁相对该树。源补丁、旧副本、主工作区产品代码与 `main` 未改。

## 交付范围

在现有 app/终端设计上实现可独立完成的「现有资源重载 + 主题/快捷键/终端展示定制」，不含可执行外部扩展加载（EXT-03.2）、扩展包管理（EXT-05.1）与图片粘贴/输入（MOD-05 / UI-06）。

- `core/ui_settings.py`：读取用户 `~/.coding-agent/settings.json` 与可信项目 `.coding-agent/settings.json` 的 `ui` 子节，解析主题预设/单项覆盖、快捷键动作与展示选项。项目 `ui` 复用 `config.project_resource_trust`，未获信任不读取。字段级错误回退默认并留诊断；设置文件无法解析时置 `load_failed`，调用方保留上一份可用配置。`UiSettings.fingerprint()` 用于重载去重。
- `cli/keys.py`：按快捷键覆盖构建输入区绑定，默认序列与历史 `new_prompt` 内联绑定一致；某动作按键全部无效时回退该动作默认序列并记录诊断。
- `cli/transcript.py`：展示快照持有主题与展示选项；工具面板配色、代码主题、reasoning 展示与工具预览行数由此读取，默认值等价历史硬编码样式（`monokai` 及三色面板）。
- `cli/render.py`：`StreamRenderer` 接受并透传 `ui` 到自建展示快照。
- `cli/chat.py`：启动解析 UI 设置并应用到输入区；新增 `/reload`，在两条轮次之间重载 UI 设置、Skills 与提示模板。UI 按内容指纹去重（相同不重复应用），技能重扫后按快照差异判断（未变不重复注册），模板每次现扫不保留持久注册。
- `cli/run_input.py`：运行中拒绝 `/reload`，提示空闲时使用；不打断当前轮次，不改运行中工具批次或待消费输入。
- `cli/skill_view.py`：新增 `SkillCache.reload`，重扫失败时抛出并保留上一份快照。

## 验证

- 新增 `tests/coding_agent/test_ui_settings.py` 共 14 项：默认值、主题预设与单项覆盖、无效主题/动作/类型回退诊断、展示选项、项目信任门控、非法 JSON 的 `load_failed` 与修正后恢复、指纹稳定/变化、`apply_ui` 应用到展示快照且无快照时安全、快捷键覆盖与无效回退、技能重载重扫但差异为空、运行中拒绝 `/reload`、chat `/reload` 首次应用/二次无变化。
- 全量离线测试 814 通过、59 跳过（命令：`python -m pytest tests -q`，使用项目 `.venv`，`PYTHONPATH` 指向隔离副本 `src` 与根）。
- 本机 Windows 执行 `python -m coding_agent --help` 正常。渲染冒烟：默认主题 `default`/`monokai` 与 `light`/`default` 的 ANSI 输出不同，工具预览行数默认 12、`light` 设 3 生效。
- chat `/reload` 用脚本输入验证：启动后修改设置，首次重载输出「已应用 UI 设置」，二次输出「UI 设置无变化」，技能首次「技能已重载」、二次「技能无变化」，模板计数正常。

## 限制

- 未实跑原生 Windows 控制台/ConPTY 下的真实按键与配色肉眼核对，也未做原生 POSIX/其他平台联验；渲染与按键以离线测试和 ANSI 冒烟为准。
- 未涉及外部扩展生命周期重载（缺 EXT-03.2），`/reload` 仅覆盖现有 Skills、提示模板与 UI 设置。
- 未做真实模型花费；配置/UI 证明不需要请求模型。
- 交付待独立审核；功能差异未暂存、提交或发布。

## 返修（2026-12-02 15:22:13 起，Asia/Shanghai）

按独立审核意见返修两项阻断，基线仍为 `ea5b0cf3aa71503656d02ab9f71da3b2d91a64fa`；旧补丁、旧证据与主工作区/main 保留。

- 阻断 1（自定义快捷键未真正生效）：`cli/chat.py` 的 `_create_prompt` 现在把解析后的 UI 传给 `new_prompt(ui)`，启动即以目标主题与绑定创建 `PromptSession`；`apply_ui` 在真实 `PromptSession` 上重建 `app.key_bindings`、清掉 prompt_toolkit 合并注册缓存，并让展示快照缓存失效。`/reload` 在两条轮次之间重绑，不改输入缓冲区、历史、默认动作或 `RunInput` 队列；重复重载以完整绑定集合替换而非追加。
- 阻断 2（同键静默覆盖）：`cli/keys.py` 新增 `resolve_bindings`，按 prompt_toolkit 规范键（含别名）检测跨动作冲突，把引入覆盖且与默认不同的动作回退该动作默认序列并记录冲突诊断，循环到无冲突；未冲突自定义键保留。
- 项目范围：UI 设置改为按当前会话绑定工作区解析（无会话时用启动工作区），`/new`、`/open`、`/fork`、`/import` 重建输入区后重新解析，使可信项目 `ui` 跟随实际会话而非启动目录。
- 模板刷新失败现在保留上一份可用模板并提示；展示快照在主题/展示变更时递增版本、清缓存，避免沿用旧配色。
- 新增测试：真实 `PromptSession` + prompt_toolkit 输入管道验证默认 Ctrl+O、默认 F2 无动作、覆盖 `toggleTool=f2` 后 F2 生效且 Ctrl+O 失效；连续重绑不叠加绑定、保留草稿与历史；跨动作/别名冲突回退；绑定工作区作用域与 chat 启动解析实际会话工作区。`tests/coding_agent/test_ui_settings.py` 共 19 项。
- 验证方式说明：按键派发用 prompt_toolkit 的 `create_pipe_input` + `DummyOutput`，这是真实 `PromptSession`/按键处理器的端到端派发，但不等同原生 Windows ConPTY；原生控制台按键与配色仍以实机为准，未在本轮证实。
