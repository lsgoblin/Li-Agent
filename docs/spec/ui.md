# UI 定制契约

本文定义终端主题、快捷键、展示选项的配置来源、校验、回退与重载边界。用户操作示例见[产品说明书](../product/manual.md#终端主题快捷键与展示)。

## 配置来源

`ui` 子节读取自用户 `~/.coding-agent/settings.json` 与可信项目 `.coding-agent/settings.json`，与 `runtime` 互不影响。项目 `ui` 遵循[项目资源信任](context.md#项目资源信任)：项目未获信任时不读取。项目 `ui` 覆盖用户 `ui` 的同名子键；未知子键交由字段校验处理并记入诊断。

```json
{
  "ui": {
    "theme": {"preset": "light", "codeTheme": "monokai"},
    "keybindings": {"toggleTool": ["f2"]},
    "display": {"toolPreviewLines": 8, "showReasoning": false}
  }
}
```

## 字段

- `ui.theme`：预设名字符串，或含 `preset` 的对象。预设为 `default`、`light`、`mono`；对象可在预设上覆盖 `userStyle`、`reasoningStyle`、`codeTheme`、`toolStyle`、`toolStyleOk`、`toolStyleError`。默认预设等价历史硬编码样式（`codeTheme` 为 `monokai`）。
- `ui.keybindings`：动作名到按键字符串或非空字符串数组。已知动作：`toggleTool`、`scrollUp`、`scrollDown`、`submit`、`complete`、`dismiss`、`newline`、`interrupt`。默认序列与历史输入区绑定一致。按键按 prompt_toolkit 解析后的规范键比较，`tab`/`c-i`、`enter`/`c-m` 等别名视为同一键。
- `ui.display.toolPreviewLines`：大于等于 1 的整数，默认 12。
- `ui.display.showReasoning`：布尔值，默认 `true`。

## 校验与回退

- 设置文件无法读取或解析（非法 JSON、超 64 KiB、非对象顶层）时，`resolve_ui_settings` 返回默认值并置 `load_failed`，调用方保留上一份可用配置；修正文件后可再次重载恢复。
- 字段级错误（未知主题、未知动作、无效按键、类型不符）只回退对应项并追加诊断，不中断启动；其余有效项照常生效。
- 快捷键跨动作冲突（含默认键与别名解析结果）不允许静默覆盖：`resolve_bindings` 检测同一规范键被多个动作占用，把引入覆盖且与默认不同的动作回退到该动作默认序列并记录冲突诊断，重复直到无冲突。默认序列之间本身不冲突，因此回退必然收敛；未冲突的自定义键保留。
- 主题应用在 `cli/transcript.py` 的展示快照上；`cli/keys.py` 构建按键绑定时，某动作的按键全部无效则回退该动作默认序列并记录诊断。默认主题与默认快捷键始终可用。

## 重载边界

- chat 仅在两条轮次之间读取命令，`/reload` 天然在安全空闲边界生效。
- `/reload` 把已校验的主题、展示与快捷键应用到实际 `PromptSession`：主题/展示使展示快照缓存失效并重绘，快捷键重建 `app.key_bindings` 并清掉 prompt_toolkit 的合并注册缓存，因此启动时的绑定和重载后的绑定都真实参与按键派发。重绑不改动输入缓冲区、历史、默认动作或 `RunInput` 队列。
- 连续重载同一设置不叠加绑定：每次以完整绑定集合替换，而非追加；内容指纹相同则不重复应用。
- 运行中的输入由 `cli/run_input.py` 处理：`/reload` 被拒绝并提示空闲时使用，不打断当前轮次，不改变运行中的工具批次或待消费输入。
- `/reload` 重新读取 UI 设置、重扫技能并重扫提示模板。UI 设置按内容指纹去重：指纹相同不重复应用；技能重扫后与上一份快照比对，内容未变则不重复注册。技能或模板扫描失败时保留上一份可用快照/模板并提示。
- 重载只读磁盘，不请求模型，不执行技能或提示模板。

## 工作区范围

UI 设置按当前会话绑定的工作区解析（无会话时用启动工作区），与技能、模板使用同一工作区来源。切换 `/new`、`/open`、`/fork`、`/import` 后重建输入区并重新解析，因此项目 `ui` 的范围跟随实际会话，而非启动目录。

## 信任与既有语义

项目 `ui` 的读取只授权资源加载，不批准 Bash 命令。重载不改变项目资源信任、命令审批、回调/运行中工具、会话快照、待消费输入与上下文语义。
