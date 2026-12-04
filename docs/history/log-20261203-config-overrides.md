# 用户与项目配置覆盖

- 日期与时区：2026-12-03 / Asia/Shanghai。关联任务：20261203-03、CTX-03。
- 基线：本地 `main` `2edc9a39afd64b997de7f9000797ae857dfc5bb9`（tree `bf7c874d27ed4fa05d1a7c3c8ca99c44cd26b04c`）。本任务补丁相对该树，未改主工作区代码与 `main`，未提交、合并或推送。

## 交付范围

在既有配置分层上补齐用户与受信项目的运行参数覆盖，不改变 Config 数据类字段与已有优先级语义。

- `src/coding_agent/config.py`：扩展 `_RUNTIME_FIELDS`，使用户与受信项目的 `runtime` 可覆盖 `contextTokenBudget`、`maxOutputTokens`、`modelMaxRetries`、`discoveryTools`，与既有 `maxSteps`、`useSummary`、`contextSafetyMargin` 共用同一套项目信任门控、最终值校验和来源诊断。
- 用户文件顶层新增默认值读取：`model`、`fallbackModels`、`bashPath`、`bashFallbackEncoding`。仅在对应环境变量完全缺失时生效；环境变量显式为空仍按显式空白处理，不回退用户默认。`fallbackModels` 去重并拒绝空白模型名，Bash 编码沿用最终值编码校验。
- 项目文件顶层同名键不读取；Bash 路径与编码只由用户设置或环境变量提供，项目设置不能改写。
- `Config.for_approval` 在 `AGENT_BASH_PATH` 缺失时轻量读取用户 `bashPath`，损坏或类型不符的用户设置被忽略，保证查看/取消审批仍可用；批准或拒绝后的继续路径仍用 `Config.from_env` 重新解析，并与审批绑定的 shell 保持一致。
- 来源诊断继续指出来源文件、具体键和最终值校验错误；不回显设置值或凭据。模型/工作区选择、旧原轮步数优先语义保持不变。

## 验证

- 定向测试：`tests/coding_agent/test_config.py`、`test_cli.py`、`test_approval.py`、`test_session_cli.py` 共 124 通过、4 跳过。
- 新增/扩展 14 个配置用例，覆盖：用户 → 受信项目 → 环境优先级、未受信项目不加载、坏值与来源定位、用户模型/回退模型默认及环境覆盖、显式空白环境阻断回退、项目顶层键忽略、用户 Bash 默认及环境覆盖、非法类型/编码、审批轻量读取与损坏设置忽略、`run` 实际入口使用用户模型与项目扩展运行参数；chat `/open` 用例同时校验项目 `contextTokenBudget`。
- 离线全量：852 通过、59 跳过（`python -m pytest tests -q`，隔离副本 `src` 与根加入 `PYTHONPATH`，项目 `.venv`）。未调用外部真实模型。

## 限制

- 未实现外部扩展加载与真实窗口校准；`imageModels`、endpoint、API key、权限/审批、工作区与会话根保持既有边界。
- 未在非 Windows 平台联验；未做真实模型请求或费用验证。
- 未与 UI-06、RUN-06 补丁实际合并；交付时另做组合冲突检查并报告。
- 交付待独立审核；功能差异未暂存、提交或发布。
