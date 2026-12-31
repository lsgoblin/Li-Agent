# 五个功能模块的设计基线与核对记录

2026-12-31 · 本地 `main` · 源码 `ce3e9ea94839`

用户要求先在主线完成开发方案。已编写[集成方案及五份专项设计](../design/features-integration.md)，在[产品范围](../product/features.md#feature-plan)和[路线图](../product/roadmap.md#feature-plan)中关联 LOCAL-02.4、MEM-01、FLOW-01、KB-01、SCH-01。未创建分支或工作树，未更改运行代码、测试、依赖和对外协议。

## 核对依据

- 架构测试限制功能包之间的直接导入。计划由宿主调度各模块，保留单层委派、原角色授权与单项交付记录。
- 现有记忆使用项目级笔记列表。新方案保留显式保存和遗忘，另行设计提取、冲突确认与格式兼容。
- 已核对联调样例的 JSON、节点依赖次序、只读角色名称及北京时间与 UTC 换算。样例描述预期行为，尚无对应的运行记录。

## 已执行的离线检查

```sh
uv run --offline --no-sync python -m pytest -q \
  tests/architecture/test_dependencies.py \
  tests/coding_agent/builtin/test_review_memory.py \
  tests/coding_agent/builtin/test_plan_todo.py \
  tests/coding_agent/features/subagent/test_roles.py \
  tests/coding_agent/features/subagent/test_service.py
```

现有基线 50 项通过。未实施或验证五个模块的新行为，未发起真实 API 调用。后续功能提交需逐项取得相应的真实模型证据。记录时文档待审核，未提交或推送。
