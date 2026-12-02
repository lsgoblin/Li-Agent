# 扩展包管理

- 日期与时区：2026-12-02 / Asia/Shanghai。关联 20261202-05、EXT-05.1（承接 20261201-05）。
- 开工 15:48:06，首版完成 16:13:52；原编号返修开工 16:50:42，返修完成 16:56:56。基线为本会话新隔离副本从本地 `5098f64` 重放已验收的 `20261202-01-joint.patch`（tree `1161b9b5…`）、`20261202-02-image-input-rework.patch`（tree `ea5b0cf3…`）与最终 `20261202-04-ui-reload-rework.patch`，核对功能树 `afefc8244ccb9d4730b617c157e408835a08c44d`。本任务补丁相对该树。源补丁、旧副本、主工作区产品代码与 `main` 未改。

## 交付范围

为 Python 分发模式实现可独立完成的静态资源包管理，不含可执行扩展装载/激活/注册（EXT-03.2）、远程索引或网络安装。

- `core/packages.py`：只接受本地 `.whl`，读取 `*.dist-info/METADATA` 的 `Name`/`Version`，只提取 `skills/` 与 `prompts/`。拒绝绝对路径、`..`、反斜杠、链接、重复路径和超限包；Python 模块、`extensions/`、构建脚本不落盘、不导入、不执行。用户作用域 `~/.coding-agent/packages`，项目作用域为 Git 根 `.coding-agent/packages`。
- 安装先解压到暂存目录再改名到版本目录，索引用临时文件替换；索引写入失败回滚新目录。更新失败保留旧版本。`pin` 在保留的各版本目录间切换活动版本。移除先把包目录移到暂存区，索引失败时恢复。单个包目录缺失或包内资源损坏时其他包继续加载；索引整体不可读时包资源跳过，内置资源不受影响，索引文件不被删除。
- `core/skill_settings.py`：用户包 `skills/` 作为 `package` 来源、可信项目包作为 `project-package` 来源加入现有发现顺序；本地技能根先于包根，项目包沿用 `project_resource_trust`。
- `core/prompt_templates.py`：用户与可信项目包 `prompts/` 目录参与现有模板发现；同一作用域内本地目录先于包目录，跨作用域按可信项目本地 > 可信项目包 > 用户本地 > 用户包合并，同名诊断沿用原格式；未信任时项目本地与项目包不参与，用户资源照常可用。
- `cli/main.py`：新增 `packages install/update/pin/list/remove`，`--scope user|project`，项目作用域使用 `--workspace`；错误走现有渲染与退出码 2。

## 验证

- 新增 `tests/coding_agent/test_packages.py` 共 15 项：用户作用域安装并记录来源/SHA-256/资源、Skills 与提示模板发现、不落盘可执行条目；项目作用域未信任不加载/信任后加载/显式拒绝；`pin` 在保留版本间切换；坏包更新保留旧副本与索引；移除只影响指定包并保留用户文件；路径穿越、绝对路径、链接条目拒绝；缺 METADATA、无静态资源、同版本不同内容拒绝；坏技能包不遮蔽其他资源；目录缺失与索引损坏隔离；同版本重装修复缺失版本目录；索引写入失败时移除回滚并保留原包；`SkillCache.reload` 安装后出现、移除后消失；真实 CLI 进程 install/list/pin 错误/remove，以及项目作用域 CLI。
- 新增 `tests/coding_agent/test_package_prompt_precedence.py` 共 4 项：可信项目包压过用户本地与用户包、项目本地压过项目包、未授信回落用户本地/用户包且项目包不可发现、包模板安装/移除在重新发现时可见，以及真实 CLI 进程单次展开。该文件在旧 05 实现（tree `85e8adaa…`）上首选用例失败（返回 `user-local`），返修后全绿。
- 合成 wheel 由测试内 `zipfile` 生成，不依赖网络、pip、uv 或构建后端。
- 全量离线测试 838 通过、59 跳过（命令：`python -m pytest tests -q`，使用项目 `.venv`，`PYTHONPATH` 指向隔离副本 `src` 与根）；新增 15 + 4 项包含在全量内。
- 冒烟：安装含 `skills/`、`prompts/`、`extensions/` 与 Python 包的 wheel 后，仅静态资源落盘；`discover_skills` 来源为 `package`，模板可发现，`extensions/` 与 Python 包目录不存在。

## 返修

独立审核 coding-agent-17（证据 `D:/temp/li-independent-dec02-05-verify/evidence/SUMMARY.md`）指出唯一阻断：`prompt_templates.py` 先载入用户本地与用户包，可信项目包只用首胜 `_merge` 补位，导致用户同名模板压过可信项目包，违背已约定语义。

- 修复：把模板发现改为先按作用域分别收集，再按「可信项目本地 > 可信项目包 > 用户本地 > 用户包」依次 `_merge`；未信任时只合并用户本地与用户包，项目本地/包不参与。`_scan` 内同名排序与诊断格式不变，Skills 顺序未改。
- 验证：新增 `test_package_prompt_precedence.py` 4 项；同一文件在旧实现 tree `85e8adaa…` 上首选用例失败（`user-local` ≠ `project-package`），返修后通过。全量 838 通过、59 跳过。
- 保留：旧 05 补丁 14 文件 69968B、SHA-256 `60971feb9f135217962cf1668813b45c7c1fa7c6777784a07f8ba9e906c4df2f`、tree `85e8adaa851c389cecfd60839132cc0f94da555c` 与旧证据不改。
- 非阻断观察（据实登记）：`install`/`remove` 的「读索引→改→写索引」未整体串行化，单进程 CLI 无影响；归档上限基于 zip 中央目录声明的 `file_size`，未做解压后真实字节二次校验。

## 限制

- 只处理已构建的本地 wheel，不执行 `pip install`、构建后端或依赖解析；不提供远程索引、网络安装、签名校验或版本范围解析。
- 可执行扩展装载、激活、注册和生命周期依赖 EXT-03.2，未实现；包内 `extensions/` 被忽略。
- 未在原生 POSIX、真实终端或真实模型链路上联验；包管理不请求模型。
- 项目作用域安装是显式命令，不自动授予项目信任；未信任项目包在发现时跳过，未提供单独的包诊断列表。
- 交付待独立审核；功能差异未暂存、提交、合并或发布。
