# 缺陷与待优化项

本文件统一记录当前已知缺陷、待优化项与已知限制的事实、位置、证据和状态。**只记事实，不写解决方案、不写修复建议、不写排期承诺。**

- 编号 `FIX-NNN` 只增不改；状态变化原地更新，保留首次发现日期。
- 每条只写：现象、证据/复现、位置、影响、状态。
- 完整证据仍留在对应报告或台账，本文件只做引用，不复制报告正文。
- 修复完成后把状态改为“已修”，证据写进报告或台账，**不删除条目**；结论被推翻时新增条目说明，不改写旧结论。

状态取值：`未修` / `待修` / `已修待验证` / `已修` / `已知限制` / `不修（附依据）`。

## 汇总

- [跨日内存增长](#fix-145)原因尚未确认。[长任务交付](#fix-147)和[交付前自验](#fix-150)缺少真实任务复验。
- [变参失败](#fix-149)的错误证据与实际进展不总是一一对应。
- 已知限制涉及[输入预算估算](#fix-006)、[中文输出捕获](#fix-008)、[单次响应截断](#fix-012)、[Bash 写入范围](#fix-022)和[混合材料提取格式](#fix-144)。

| 编号 | 类型 | 标题 | 发现日期 | 状态 |
| --- | --- | --- | --- | --- |
| [FIX-001](#fix-001) | 缺陷 | 会话日志体积随步数平方增长 | 2026-11-23 | 已修 |
| [FIX-002](#fix-002) | 优化项 | 快照内 `recent_actions` 重复保存工具参数 | 2026-11-24 | 已修 |
| [FIX-003](#fix-003) | 缺陷 | CLI 未完成误报退出码 2，审批决定提示不清 | 2026-11-22 | 已修 |
| [FIX-004](#fix-004) | 缺陷 | `context_overflow` 后无可用恢复路径 | 2026-11-23 | 已修 |
| [FIX-005](#fix-005) | 缺陷 | `diagnose` 对 `context_overflow` 的恢复提示与实际不符 | 2026-11-23 | 已修 |
| [FIX-006](#fix-006) | 已知限制 | 输入预算按字节估算，与模型 token 窗口不对应 | 2026-11-23 | 已知限制 |
| [FIX-007](#fix-007) | 缺陷 | 审批详情移出视口、长参数展开仍省略中段 | 2026-11-11 | 已修 |
| [FIX-008](#fix-008) | 已知限制 | 重定向输出中文乱码（捕获端） | 2026-11-22 | 已知限制 |
| [FIX-009](#fix-009) | 优化项 | 会话无保留期与归档机制 | 2026-11-23 | 已修 |
| [FIX-010](#fix-010) | 缺陷 | 独立终端下 chat 工具块重绘错位、历史重复出现 | 2026-11-25 | 已修 |
| [FIX-011](#fix-011) | 缺陷 | Ctrl+O 展开后工具块内残留旧单元格 | 2026-11-25 | 已修 |
| [FIX-012](#fix-012) | 已知限制 | 单次模型响应触顶后，建站任务在写入源码前停止 | 2026-12-10 | 已知限制 |
| [FIX-013](#fix-013) | 缺陷 | 浅色终端的 Markdown 行内代码显示黑底 | 2026-12-12 | 已修 |
| [FIX-014](#fix-014) | 缺陷 | 自动摘要来源超出预算后未生成历史摘要 | 2026-12-13 | 已修 |
| [FIX-015](#fix-015) | 已知限制 | 截断后的彩色终端输出经转义仍超过输入预算 | 2026-12-13 | 已修 |
| [FIX-016](#fix-016) | 缺陷 | 基础配置自动限制单次输出为 4,000 | 2026-12-15 | 已修 |
| [FIX-017](#fix-017) | 缺陷 | 交互式 run、resume 和 approval 遇到 Bash 审批直接退出 | 2026-12-15 | 已修 |
| [FIX-018](#fix-018) | 缺陷 | npm 安装命令简写与全称的审批分类不同 | 2026-12-15 | 已修 |
| [FIX-019](#fix-019) | 性能 | Live 每片重排全部历史 | 2026-12-16 | 已修 |
| [FIX-020](#fix-020) | 性能 | 恢复后丢失主请求前缀计量 | 2026-12-16 | 已修 |
| [FIX-021](#fix-021) | 缺陷 | 参数未拼完时断流缺少阶段证据 | 2026-12-16 | 已修 |
| [FIX-022](#fix-022) | 已知限制 | 任务限定项目内写入时 Bash 仍能写到外部 | 2026-12-16 | 已知限制 |
| [FIX-023](#fix-023) | 测试缺陷 | macOS 下两项终端按键测试与剪贴板空图测试失败 | 2026-12-18 | 已修 |
| [FIX-024](#fix-024) | 缺陷 | 切换工作区后沿用原项目配置和一次性授权 | 2026-12-18 | 已修 |
| [FIX-025](#fix-025) | 缺陷 | 借入的项目扩展在持久授权撤销后仍提供工具 | 2026-12-18 | 已修 |
| [FIX-026](#fix-026) | 缺陷 | 激活回调抛出取消异常时未调用清理回调 | 2026-12-18 | 已修 |
| [FIX-027](#fix-027) | 缺陷 | 跨工作区重建时覆盖 SDK 显式重试设置 | 2026-12-18 | 已修 |
| [FIX-028](#fix-028) | 缺陷 | 规划模式工具清单出现受限命令名 | 2026-12-21 | 已修 |
| [FIX-029](#fix-029) | 缺陷 | 截图输出目录与图片工具可读范围不一致 | 2026-12-21 | 已修 |
| [FIX-030](#fix-030) | 缺陷 | 同批不同参数的工具失败触发无进展停止 | 2026-12-21 | 已修 |
| [FIX-031](#fix-031) | 缺陷 | 最终正文为空仍标记成功 | 2026-12-21 | 已修 |
| [FIX-032](#fix-032) | 缺陷 | 普通 Chat 重复显示工具卡片，最终答复滚出可视区 | 2026-12-21 | 已修 |
| [FIX-033](#fix-033) | 缺陷 | 隔离浏览器合法 302 导航失败 | 2026-12-21 | 已修 |
| [FIX-034](#fix-034) | 缺陷 | 轮次结束时替代注册表缺少清理方法 | 2026-12-21 | 已修 |
| [FIX-035](#fix-035) | 缺陷 | 搜索旧凭据复用和转义回显 | 2026-12-21 | 已修 |
| [FIX-036](#fix-036) | 缺陷 | 搜索引用在链接中间截断 | 2026-12-21 | 已修 |
| [FIX-037](#fix-037) | 缺陷 | 抓取遗漏重复响应头中的禁止缓存指令 | 2026-12-21 | 已修 |
| [FIX-038](#fix-038) | 缺陷 | 调用预算用尽后不能主动关闭浏览器 | 2026-12-21 | 已修 |
| [FIX-039](#fix-039) | 缺陷 | 无效 Attach 丢失当前浏览器上下文 | 2026-12-21 | 已修 |
| [FIX-040](#fix-040) | 缺陷 | 拒绝表单导航后下一次打开合法页面失败 | 2026-12-21 | 已修 |
| [FIX-041](#fix-041) | 缺陷 | 隐藏容器中的嵌套样式使正文提取异常 | 2026-12-21 | 已修 |
| [FIX-042](#fix-042) | 缺陷 | HEAD 请求按实体长度误报超限 | 2026-12-21 | 已修 |
| [FIX-043](#fix-043) | 缺陷 | 浏览器导航超时仍有在途请求 | 2026-12-21 | 已修 |
| [FIX-044](#fix-044) | 测试缺陷 | Bash 中断夹具找不到 python，未等到启动标记 | 2026-12-21 | 已修 |
| [FIX-045](#fix-045) | 缺陷 | Bash 与搜索子进程继承宿主凭据变量 | 2026-12-22 | 已修 |
| [FIX-046](#fix-046) | 缺陷 | 单端点配置更改地址后可以直接追加旧会话 | 2026-12-22 | 已修 |
| [FIX-047](#fix-047) | 缺陷 | 扩展入口变化后旧的已绑定调用仍然有效 | 2026-12-22 | 已修 |
| [FIX-048](#fix-048) | 缺陷 | 运行时摘要提示变化导致冻结输入与原用量不匹配 | 2026-12-22 | 已修 |
| [FIX-049](#fix-049) | 缺陷 | 连接中断后额外发出未计入预算的 GET | 2026-12-22 | 已修 |
| [FIX-050](#fix-050) | 缺陷 | 递归搜索返回应用停用标记内容 | 2026-12-22 | 已修 |
| [FIX-051](#fix-051) | 缺陷 | 搜索返回多硬链接文件正文 | 2026-12-22 | 已修 |
| [FIX-052](#fix-052) | 测试缺陷 | 临时路径较长时审批面板的整行断言失败 | 2026-12-22 | 已修 |
| [FIX-053](#fix-053) | 测试缺陷 | macOS 临时路径影响凭据与 RPC 测试断言 | 2026-12-23 | 已修 |
| [FIX-054](#fix-054) | 缺陷 | 初始化和用户默认模型接受空 ID | 2026-12-23 | 已修 |
| [FIX-055](#fix-055) | 缺陷 | 分支摘要展示误接入 `run --no-stream` | 2026-11-09 | 已修 |
| [FIX-056](#fix-056) | 测试缺陷 | 输入历史测试在历史加载前发送上方向键 | 2026-11-09 | 已修 |
| [FIX-057](#fix-057) | 缺陷 | 诊断统计不兼容旧日志的空工具调用字段 | 2026-11-09 | 已修 |
| [FIX-058](#fix-058) | 缺陷 | 恢复已完成会话仍追加执行记录 | 2026-11-10 | 已修 |
| [FIX-059](#fix-059) | 测试缺陷 | 配置测试残留的环境变量干扰缺少密钥用例 | 2026-11-10 | 已修 |
| [FIX-060](#fix-060) | 缺陷 | 斜杠命令补全菜单无法及时用 Esc 关闭 | 2026-11-11 | 已修 |
| [FIX-061](#fix-061) | 缺陷 | 精确命令 `/session` 被补成 `/sessions` | 2026-11-11 | 已修 |
| [FIX-062](#fix-062) | 缺陷 | 窄终端忽略指定宽度或显示窗口过小 | 2026-11-11 | 已修 |
| [FIX-063](#fix-063) | 缺陷 | 待审批工具被显示为执行失败 | 2026-11-11 | 已修 |
| [FIX-064](#fix-064) | 缺陷 | Windows 未识别 Git 安装目录中的原生 Bash | 2026-11-13 | 已修 |
| [FIX-065](#fix-065) | 缺陷 | 慢速输出回调导致另一条管道丢失尾部 | 2026-11-13 | 已修 |
| [FIX-066](#fix-066) | 缺陷 | 旧版 WSL 在父进程退出后丢失后代输出 | 2026-11-13 | 已修 |
| [FIX-067](#fix-067) | 测试缺陷 | 接口异常用例误判认证拒绝且漏传模型参数 | 2026-11-13 | 已修 |
| [FIX-068](#fix-068) | 缺陷 | 通用汇报要求干扰精确格式回复 | 2026-11-13 | 已修 |
| [FIX-069](#fix-069) | 测试缺陷 | 临时会话测试受本地输出上限影响 | 2026-11-21 | 已修 |
| [FIX-070](#fix-070) | 测试缺陷 | 上下文集成测试的预算与实际请求不符 | 2026-11-25 | 已修 |
| [FIX-071](#fix-071) | 缺陷 | 旧会话中的字面文件标签被误删 | 2026-11-28 | 已修 |
| [FIX-072](#fix-072) | 缺陷 | 文件引用预检漏算分支摘要并提前移除队列消息 | 2026-11-28 | 已修 |
| [FIX-073](#fix-073) | 缺陷 | 负数用量导致合法回复未保存 | 2026-11-28 | 已修 |
| [FIX-074](#fix-074) | 缺陷 | 布尔用量参与预算校准导致多发请求 | 2026-11-28 | 已修 |
| [FIX-075](#fix-075) | 缺陷 | 无效项目步数阻断已有会话审批与恢复 | 2026-11-28 | 已修 |
| [FIX-076](#fix-076) | 缺陷 | 切换会话后误报启动目录配置来源 | 2026-11-28 | 已修 |
| [FIX-077](#fix-077) | 缺陷 | 可信项目内仅含 Skills 设置的目录联接被拒绝 | 2026-11-28 | 已修 |
| [FIX-078](#fix-078) | 缺陷 | JSONL 消费端提前关闭后进程退出码变为 120 | 2026-12-01 | 已修 |
| [FIX-079](#fix-079) | 缺陷 | 标准输入输出 RPC 断管后退出异常 | 2026-12-01 | 已修 |
| [FIX-080](#fix-080) | 缺陷 | 图片的 Base64 数据被计入文本预算 | 2026-12-02 | 已修 |
| [FIX-081](#fix-081) | 缺陷 | 切换到不支持图片的模型后仍发送历史图片 | 2026-12-02 | 已修 |
| [FIX-082](#fix-082) | 缺陷 | 启动和重载后自定义快捷键未生效 | 2026-12-02 | 已修 |
| [FIX-083](#fix-083) | 缺陷 | 不同动作的等价快捷键静默覆盖 | 2026-12-02 | 已修 |
| [FIX-084](#fix-084) | 缺陷 | 用户模板遮盖可信项目包中的同名模板 | 2026-12-02 | 已修 |
| [FIX-085](#fix-085) | 缺陷 | 重试后因协议错误或输出触顶停止时缺少结束事件 | 2026-12-03 | 已修 |
| [FIX-086](#fix-086) | 缺陷 | 扩展可占用内建命令且其他能力未回滚 | 2026-12-05 | 已修 |
| [FIX-087](#fix-087) | 缺陷 | 扩展事件回调修改了其他订阅者收到的数据 | 2026-12-05 | 已修 |
| [FIX-088](#fix-088) | 缺陷 | 审批后继续执行 Bash 时扩展收不到工具事件 | 2026-12-05 | 已修 |
| [FIX-089](#fix-089) | 缺陷 | 归档清理未能保证删除对象与已校验文件一致 | 2026-12-05 | 已修 |
| [FIX-090](#fix-090) | 缺陷 | 扩展入口元数据不可读导致聊天启动退出 | 2026-12-05 | 已修 |
| [FIX-091](#fix-091) | 缺陷 | TCP RPC 在运行前断开时未及时取消预检 | 2026-12-05 | 已修 |
| [FIX-092](#fix-092) | 缺陷 | 切换分支后请求重复携带同源新旧摘要 | 2026-12-06 | 已修 |
| [FIX-093](#fix-093) | 缺陷 | 模板预算预检计入无法激活的新版本工具 | 2026-12-06 | 已修 |
| [FIX-094](#fix-094) | 缺陷 | 凭据脱敏误遮盖固定事件状态 | 2026-12-06 | 已修 |
| [FIX-095](#fix-095) | 缺陷 | 自由格式结束原因中的已知凭据仍写入会话和指标 | 2026-12-06 | 已修 |
| [FIX-096](#fix-096) | 缺陷 | 切换摘要未复用当前聊天的活动扩展 | 2026-12-06 | 已修 |
| [FIX-097](#fix-097) | 测试缺陷 | RPC 测试替身不兼容异步上下文预检 | 2026-12-06 | 已修 |
| [FIX-098](#fix-098) | 缺陷 | 完整长回复要等下一次输入才写入终端历史 | 2026-12-11 | 已修 |
| [FIX-099](#fix-099) | 测试缺陷 | 未安装 Bash 的测试在 macOS 仍找到系统 Bash | 2026-12-11 | 已修 |
| [FIX-100](#fix-100) | 缺陷 | 接入编辑差异视图后输入快捷键注册顺序改变 | 2026-12-11 | 已修 |
| [FIX-101](#fix-101) | 缺陷 | 预算来源脱敏误改图片用例中的日志键 | 2026-12-12 | 已修 |
| [FIX-102](#fix-102) | 测试缺陷 | 普通聊天伪终端未提供窗口高度 | 2026-12-12 | 已修 |
| [FIX-103](#fix-103) | 缺陷 | 分支摘要预检漏算委派工具 | 2026-12-13 | 已修 |
| [FIX-104](#fix-104) | 测试缺陷 | 聊天测试在输入框空闲前发送追问 | 2026-12-13 | 已修 |
| [FIX-105](#fix-105) | 测试缺陷 | 恢复测试将合成文件写入本机配置的工作区 | 2026-12-14 | 已修 |
| [FIX-106](#fix-106) | 缺陷 | 审批后恢复输出时重复打印上一段正文 | 2026-12-16 | 已修 |
| [FIX-107](#fix-107) | 缺陷 | 受限任务的工具表包含与发现工具同名的扩展 | 2026-12-16 | 已修 |
| [FIX-108](#fix-108) | 缺陷 | 导入或注册被取消后扩展候选仍有残留 | 2026-12-18 | 已修 |
| [FIX-109](#fix-109) | 缺陷 | 扩展清理回调被取消或重入时中断后续清理 | 2026-12-18 | 已修 |
| [FIX-110](#fix-110) | 缺陷 | 激活失败时回退到已失去授权的旧扩展 | 2026-12-18 | 已修 |
| [FIX-111](#fix-111) | 缺陷 | 扩展包批量激活被取消时已发布前序工具 | 2026-12-18 | 已修 |
| [FIX-112](#fix-112) | 缺陷 | 同批后续插件撤权后前序插件仍发布能力 | 2026-12-18 | 已修 |
| [FIX-113](#fix-113) | 缺陷 | 审批开始通知后撤权仍可能执行命令 | 2026-12-18 | 已修 |
| [FIX-114](#fix-114) | 缺陷 | 请求前取消导致 RPC 最终状态未保存 | 2026-12-18 | 已修 |
| [FIX-115](#fix-115) | 缺陷 | 插件配置变化后仍复用或回退旧实例 | 2026-12-18 | 已修 |
| [FIX-116](#fix-116) | 缺陷 | 插件日志遗漏嵌套配置脱敏并误处理命名参数 | 2026-12-18 | 已修 |
| [FIX-117](#fix-117) | 缺陷 | 卸载扩展包后旧绑定仍可调用包工具 | 2026-12-18 | 已修 |
| [FIX-118](#fix-118) | 缺陷 | 禁用旧版扩展入口后借入或刷新仍保留其能力 | 2026-12-18 | 已修 |
| [FIX-119](#fix-119) | 缺陷 | 仅检查工具清单时仍可执行工具 | 2026-12-18 | 已修 |
| [FIX-120](#fix-120) | 缺陷 | 正常轮次借入预览实例后可跳过激活检查 | 2026-12-18 | 已修 |
| [FIX-121](#fix-121) | 缺陷 | 轮次结束或取消后旧工具绑定仍有效 | 2026-12-18 | 已修 |
| [FIX-122](#fix-122) | 缺陷 | 切换工作区或撤销技能信任后仍沿用旧技能目录 | 2026-12-18 | 已修 |
| [FIX-123](#fix-123) | 缺陷 | 异步可调用对象未在插件入口预检时被拒绝 | 2026-12-18 | 已修 |
| [FIX-124](#fix-124) | 缺陷 | 压缩及回退路径漏发插件事件 | 2026-12-18 | 已修 |
| [FIX-125](#fix-125) | 缺陷 | 聊天 Shell 快捷命令未完整执行命令和结果检查 | 2026-12-18 | 已修 |
| [FIX-126](#fix-126) | 缺陷 | 插件捕获取消异常后 SDK 取消失效 | 2026-12-18 | 已修 |
| [FIX-127](#fix-127) | 缺陷 | 旧异步任务可改写下一轮插件状态 | 2026-12-18 | 已修 |
| [FIX-128](#fix-128) | 缺陷 | Review 预设重新打开宿主已关闭的搜索 | 2026-12-18 | 已修 |
| [FIX-129](#fix-129) | 缺陷 | 必需插件注册失败后仍保存追问 | 2026-12-18 | 已修 |
| [FIX-130](#fix-130) | 缺陷 | 插件快捷键重复绑定并与宿主自定义按键冲突 | 2026-12-18 | 已修 |
| [FIX-131](#fix-131) | 缺陷 | 欢迎页和会话切换会丢失宿主强制 Plan 限制 | 2026-12-18 | 已修 |
| [FIX-132](#fix-132) | 缺陷 | 历史分叉后聊天仍使用父会话的权限配置 | 2026-12-18 | 已修 |
| [FIX-133](#fix-133) | 测试缺陷 | 插件测试与已有测试模块重名导致收集失败 | 2026-12-18 | 已修 |
| [FIX-134](#fix-134) | 缺陷 | 连续重载丢失技能变更比较快照 | 2026-12-19 | 已修 |
| [FIX-135](#fix-135) | 缺陷 | 未选服务商缺少凭据也会影响欢迎页确认工作区 | 2026-12-21 | 已修 |
| [FIX-136](#fix-136) | 缺陷 | 跨片脱敏后 Base64 补位显示异常 | 2026-12-22 | 已修 |
| [FIX-137](#fix-137) | 缺陷 | 旧 RPC 客户端附带权限字段时提交失败 | 2026-12-22 | 已修 |
| [FIX-138](#fix-138) | 缺陷 | 点击未授权表单时等待超时 | 2026-12-22 | 已修 |
| [FIX-139](#fix-139) | 测试缺陷 | 三容器审批联验缺少拒绝后的结束事件 | 2026-12-22 | 已修 |
| [FIX-140](#fix-140) | 缺陷 | 批准执行的 MCP 工具在审计中被归为 Bash | 2026-12-22 | 已修 |
| [FIX-141](#fix-141) | 测试缺陷 | MCP 强杀测试因子进程主目录不同提前终止 | 2026-12-22 | 已修 |
| [FIX-142](#fix-142) | 测试缺陷 | 并发预算测试误把提交顺序当作受理顺序 | 2026-12-22 | 已修 |
| [FIX-143](#fix-143) | 测试缺陷 | 资源上限测试未实际触发临时盘限制 | 2026-12-22 | 已修 |
| [FIX-144](#fix-144) | 已知限制 | 文件与网页混合提取偶尔附加格式外说明 | 2026-12-22 | 已知限制 |
| [FIX-145](#fix-145) | 性能 | 跨日负载下内存采样中位数上升 | 2026-12-23 | 未修 |
| [FIX-146](#fix-146) | 缺陷 | 自动摘要失败后，后续轮次未扩大摘要覆盖范围 | 2026-12-24 | 已修 |
| [FIX-147](#fix-147) | 缺陷 | 长任务持续执行至超时，仍未交付目标文件 | 2026-12-24 | 已修待验证 |
| [FIX-148](#fix-148) | 缺陷 | Bash 省略超时参数时，单条命令可阻塞主循环数小时 | 2026-12-24 | 已修 |
| [FIX-149](#fix-149) | 优化项 | 无进展检测无法仅凭参数不同的连续失败判定停滞 | 2026-12-24 | 已知限制 |
| [FIX-150](#fix-150) | 缺陷 | 交付前自验未覆盖全部要求，正常结束后仍有检查失败 | 2026-12-24 | 已修待验证 |
| [FIX-151](#fix-151) | 优化项 | 服务商模型目录缺少启动时自动发现和会话内手动刷新 | 2026-12-26 | 已修待验证 |
| [FIX-152](#fix-152) | 优化项 | OpenAI 兼容服务商无法选择 Responses API | 2026-12-26 | 已修待验证 |
| [FIX-153](#fix-153) | 优化项 | 模型思考强度动态调整与可用档位识别 | 2026-12-26 | 已修待验证 |
| [FIX-154](#fix-154) | 缺陷 | 子任务等待审批时撤权无响应，取消后迟到选择仍能执行 | 2026-12-29 | 已修 |
| [FIX-155](#fix-155) | 缺陷 | 短占位凭据会破坏委派结果字段和查询标识 | 2026-12-29 | 已修 |
| [FIX-156](#fix-156) | 缺陷 | 模型流吞掉取消后，迟到的子任务工具仍可执行 | 2026-12-29 | 已修 |
| [FIX-157](#fix-157) | 缺陷 | 插件屏蔽的委派正文仍出现在父级记录与查询 | 2026-12-29 | 已修 |
| [FIX-158](#fix-158) | 缺陷 | 委派结果未能写入时父会话仍继续请求模型 | 2026-12-29 | 已修 |
| [FIX-159](#fix-159) | 缺陷 | 手动定向追问中断后可能交给父模型或补交后无法继续 | 2026-12-30 | 已修 |
| [FIX-160](#fix-160) | 缺陷 | 子任务已完成时仍接受并丢弃方向调整 | 2026-12-30 | 已修 |
| [FIX-161](#fix-161) | 缺陷 | 定向追问首次声明仅项目内写入时仍能委派 | 2026-12-30 | 已修 |
| [FIX-162](#fix-162) | 缺陷 | 子任务结束后的独立追问可混入上一轮变更证据 | 2026-12-30 | 已修 |
| [FIX-163](#fix-163) | 缺陷 | 补交时插件屏蔽结果后仍可查询正文并复用 | 2026-12-30 | 已修 |

---

<a id="fix-001"></a>
## FIX-001 会话日志体积随步数平方增长

- 类型：缺陷
- 发现日期：2026-11-23（`ee68792d`），2026-11-24 复现（`06619334`）
- 状态：已修，见[合成负载与恢复验证](../history/log-20261127-session-persistence.md)

**现象**：单个会话 JSONL 文件随步数近似平方增长。实测 `.agent-sessions/ee68792da3944791a11ee62e483052e8.jsonl` 为 49.28 MB（80 步 / 168 条消息），`.agent-sessions/06619334431347b693cc4c9f328165d4.jsonl` 为 92.26 MB（136 步 / 289 条消息）。

**证据**：两份文件的 `state` 记录分别占 99.6% 和 99.7%；末快照只有 0.51 MB 和 0.59 MB；按记录字节统计，重复的历史内容约占全文件 99%。

**位置**：基线 `98be4cf` 的 `src/coding_agent/core/session.py`（`append_step` 及其他追加路径）和 `src/coding_agent/app.py`（每步 checkpoint 调用）。

**影响**：磁盘占用随会话变长快速上升；每次 `append_step` 先 `_read` 整个文件再追加，落盘路径耗时随文件增大而增加（上述 92 MB 会话累计读取量约 GB 级）。

<a id="fix-002"></a>
## FIX-002 快照内 `recent_actions` 重复保存工具参数

- 类型：优化项
- 发现日期：2026-11-24
- 状态：已修，见[签名与旧日志兼容验证](../history/log-20261127-session-persistence.md)

**现象**：每份快照的 `recent_actions` 保存完整工具参数（bash 命令全文、write 文件内容），同一份内容在 `messages` 与 `recent_actions` 中各存一遍。

**证据**：`06619334` 末快照中 `recent_actions` 164.1 KB，占该快照 28%；其中 bash 125 条 104.9 KB、write 5 条 47.4 KB、edit 4 条 2.4 KB。

**位置**：基线 `98be4cf` 的 `src/agent_core/state.py`（`recent_actions` 字段和 `record_action`）；`src/agent_core/loop.py` 中 `record_action` 的调用处。

**影响**：与 FIX-001 叠加，进一步放大每份快照体积。

<a id="fix-003"></a>
## FIX-003 CLI 未完成误报退出码 2，审批决定提示不清

- 类型：缺陷
- 发现日期：2026-11-22
- 状态：已修

**现象**：基线 `98be4cf`（Typer 0.27.3）复验，审批取消或审批后任务暂停、分支摘要失败、手动压缩摘要失败均返回 2。审批已有 `stop_reason` 字段，取消缺少明确提示。分支摘要与压缩均已有未完成提示，分支 ID 先于摘要结果输出。

**证据**：首次发现见 [Skills 实测报告第 4 节](../reports/20261122-skills-live.md)。修复后的 [会话 CLI 离线回归](../../tests/coding_agent/test_session_cli.py) 验证三条命令正常成功返回 0、未完成返回 1、配置或参数错误返回 2，并覆盖原因、输出顺序、模拟凭据脱敏和审批暂停状态。

独立审核复现两项缺口：三条命令回显了去除首尾空格后的合成凭据；合法配置下 `compact` 的摘要请求超预算返回 2。返修后的离线回归覆盖带空格的合成凭据、超预算返回 1 且保留原会话记录、存储错误返回 2。

**位置**：基线 `src/coding_agent/cli/main.py` 三个命令在捕获 `RuntimeError` 的 `try` 块内触发 `typer.Exit(code=1)`。锁定版本的 `typer.Exit` 继承 `RuntimeError`。

**影响**：脚本将业务未完成识别为配置或参数错误。审批取消后，操作者只能从状态字段判断会话仍暂停。

<a id="fix-004"></a>
## FIX-004 `context_overflow` 后无可用恢复路径

- 类型：缺陷
- 发现日期：2026-11-23
- 状态：已修

**现象**：当最新一组工具结果单独超出输入预算时，会话停在 `context_overflow`：`resume` 立即复现溢出；`compact` 报“没有新增的可压缩历史”；`fork` 报“会话尚未完成”；提交新消息被 `next_turn` 守卫拒绝。

**证据**：`docs/reports/20261123-context-exhaustion.md` 场景 A 与 A2～A5。复验见 [阶段记录](../history/log-20261127-context-recovery.md)。

**位置**：`src/coding_agent/core/context.py`（`compact` 在最新组超预算时抛 `OverflowError`）；`src/agent_core/loop.py:141`（映射为 `context_overflow`）。

**影响**：会话成为死局，只能另开会话；原始历史与已产生的工具结果仍留在文件中。

<a id="fix-005"></a>
## FIX-005 `diagnose` 对 `context_overflow` 的恢复提示与实际不符

- 类型：缺陷
- 发现日期：2026-11-23
- 状态：已修

**现象**：`diagnose` 在 `context_overflow` 状态下输出“可尝试 resume”，但 `resume` 只会立即复现同一溢出。

**证据**：`docs/reports/20261123-context-exhaustion.md` 第 5 节第 2 条。独立审核另复现了两种失效建议，即超预算来源为调用参数且工具结果正文很短，以及诊断时指定自定义会话目录。复验见 [阶段记录](../history/log-20261127-context-recovery.md#2026-11-28-审核返修)；2026-12-05 在精确主线 `787b236` 复核短结果、自定义目录与特殊字符并通过，见 [FIX-005 复验](../history/log-20261205-fix005-verify.md)。

**位置**：`src/coding_agent/cli/render.py:91`（`context_overflow` 原因文案）、`src/coding_agent/cli/render.py:121-122`（`can_try_resume` 提示）。

**影响**：诊断文案引导用户走一条必然失败的恢复路径。

<a id="fix-006"></a>
## FIX-006 输入预算按字节估算，与模型 token 窗口不对应

- 类型：已知限制
- 发现日期：2026-11-23
- 状态：已知限制

**现象**：`estimate_prompt_tokens` 返回 UTF-8 字节数加封装余量，不是 token 数；中文密集内容约为 2 字节/token。首次记录时的配置 `AGENT_CONTEXT_TOKEN_BUDGET=1000000`、`AGENT_MAX_OUTPUT_TOKENS=393216`、`AGENT_CONTEXT_SAFETY_MARGIN=4000`，对应 `input_budget=602784` 字节。

**证据**：`docs/reports/20261123-context-exhaustion.md` 第 3 节及[独立样本对照](../reports/20261214-token-calibration/README.md)。前缀变化后仍有估算误差，其他模型和真实图片计量未覆盖。

**位置**：`src/coding_agent/core/context.py`（`estimate_prompt_tokens`）；`src/coding_agent/config.py`（预算计算）。

**影响**：“预算内”不保证“模型窗口内”；超出真实窗口时以 `model_error` 失败，而不是 `context_overflow`。

<a id="fix-007"></a>
## FIX-007 审批详情移出视口、长参数展开仍省略中段

- 类型：缺陷
- 发现日期：2026-11-11
- 状态：已修，见 `d8031d9` 和[合并后复验](../history/log-20261222-mcp-approval.md)（2026-12-05 在当前主线复现并返修；登记 20261111-13/14、20261205-05）

**现象**：80×24 PTY 下首次输入批准短语后，审批详情与提示随 Transcript 重绘移出当前视口；长参数在 Ctrl+O 展开后仍省略中段。

**证据**：[初次审批反馈核验](../history/archive/day10-log.md)；复现与返修记录见 [2026-12-05 FIX-007 审批视口与长参数](../history/log-20261205-fix007-approval-viewport.md)。

**位置**：`src/coding_agent/cli/chat.py`、`src/coding_agent/cli/transcript.py`、`src/coding_agent/cli/render.py`（审批展示相关路径）。

**影响**：用户在批准前无法完整核对命令参数与绑定信息。

<a id="fix-008"></a>
## FIX-008 重定向输出中文乱码（捕获端）

- 类型：已知限制
- 发现日期：2026-11-22
- 状态：已知限制

**现象**：输出按 UTF-8 写入，Windows 控制台按 GBK 显示，重定向或直接查看时中文呈乱码。

**证据**：见 [Skills 实测](../reports/20261122-skills-live.md)及[上下文耗尽记录](../reports/20261123-context-exhaustion.md)第 5 节第 4 条。

**位置**：捕获/显示端，不涉及落盘编码。

**影响**：不影响会话文件与产物内容；影响人眼阅读与截图证据。

<a id="fix-009"></a>
## FIX-009 会话无保留期与归档机制

- 类型：优化项
- 发现日期：2026-11-23
- 状态：已修，见 `6fceeaa` 和[合并后复验](../history/log-20261222-mcp-approval.md)。

**首次现象**：`.agent-sessions` 只有按 ID 的读写、列表与锁，没有保留期、归档或清理策略；实测 53 个会话文件共 123.4 MB，其中 3 个文件占约 99 MB。

**证据**：2026-11-23 本地统计。复核范围见[会话归档验证记录](../history/log-20261205-session-archive.md)。

**首次位置**：`src/coding_agent/core/session.py`（`list_sessions` 等方法之外无保留策略）。

**影响**：旧会话持续占用磁盘；删除需用户手工处理。

<a id="fix-010"></a>
## FIX-010 独立终端下 chat 工具块重绘错位、历史重复出现

- 类型：缺陷
- 发现日期：2026-11-25
- 状态：已修（2026-11-26 用户真实终端复验未发现问题）

**现象**：在 Windows Terminal 里的 cmd.exe 跑 chat，一次 bash 输出 200 行后按 Ctrl+O 展开，屏幕出现「你 >」提示符在上、工具块面板在下的错位；提示符上方还重复出现上一轮的「等待模型 · step=N」「运行结束 · done · 已保存」与整份工具块；面板内还有与内容无关的残留单元格（`line-178` 左侧的「6」、`line-185` 附近的「走」）。多轮对话后，历史轮次在同一屏里被再次整份画出。会话数据、工具结果与停止状态均正确。

**证据**：用户终端截图 3 张（2026-11-25 21:20 前后，Windows Terminal + `cmd.exe`，窗口 1764×964～1680×965）：① 未展开时整份工具块与两轮通知被重画两次，两个「你 >」；② Ctrl+O 展开后面板画在提示符下方，首行从 `line-173` 开始、无顶部边框，夹杂「6」「走」残留；③ 多轮（step=2～5）后历史轮次在同一屏重复出现。离线对照：单帧渲染（80/100/101 列）布局正确；连续两次 `prompt_async` 时第二帧仍重复打印第一轮已显示的 transcript 行（`line-1` 等标记在第二帧出现 26 次），见 `D:\temp\li25-verify\diag-screen.py`～`diag-screen5.py`。

**位置**：`src/coding_agent/cli/chat.py:148-158`（`area_height` 与把 transcript 区插入 prompt 布局）、`src/coding_agent/cli/transcript.py:100-113`（整份 transcript 的 `ansi_lines`/`formatted` 裁剪）；每轮对话由 `prompt_async` 重新渲染整份记录，旧帧留在终端回滚区；记录区高度随内容变化，Ctrl+O 触发的增量重绘会留下旧单元格。

**渲染序列证据**：抓取两轮 `prompt_async` 的输出流，第二帧起始序列为 `ESC[?2004h ESC[?25l ESC[0m ESC[?7l ESC[0m ESC[J`，**不含任何绝对定位**（没有 `ESC[1;1H`/`ESC[H`），随后直接绘制整份记录——即新帧从第一帧结束处的光标位置往下画，第一帧不擦除；`ESC[J` 只清光标以下区域，清不到上方的旧帧。

**影响**：长工具块（尤其展开后）与多轮对话下，屏幕出现重复历史与错位，难以按时间顺序阅读；不影响保存、恢复与工具实际结果。与 FIX-007（审批详情移出视口）同类，但触发条件是整份重画与动态高度，不是单块高度。

**复现条件**（2026-11-25 确认）：Windows Terminal + cmd.exe 可复现；与 Ctrl+O 相关；重复出现的程度看历史长度与块高，间歇发生。

**复验**　2026-11-25 离线回归 681 项通过、4 项跳过。2026-11-26 [用户终端复验](../tasks/20261125-tasks.md#20261125-08-修复后的回归与真实终端复验)覆盖多轮、长块展开、中止、`/new` 和审批展示，未再观察到历史重绘错位。

<a id="fix-011"></a>
## FIX-011 Ctrl+O 展开后工具块内残留旧单元格

- 类型：缺陷
- 发现日期：2026-11-25
- 状态：已修（随 FIX-010 修复，2026-11-26 用户复验未发现问题）

**现象**：同上场景按 Ctrl+O 展开 200 行工具块后，块内随机位置出现与内容无关的残留字符：`line-178` 左侧一个「6」、`line-185` 附近一个「走」。截图同时显示面板顶部边框缺失，首行直接从 `line-173` 开始。

**证据**：用户终端截图（2026-11-25，1666×960，Windows Terminal + cmd.exe）；同批截图中未展开时无此现象。

**位置**：`src/coding_agent/cli/chat.py:148-158`（`area_height` 随内容变化，展开瞬间记录区高度跳变）、`src/coding_agent/cli/transcript.py:100-113`（整份 `ansi_lines` 重渲染）；高度变化与整份重画叠加时，增量重绘未覆盖旧单元格。

**影响**：展开长块时画面出现噪点，影响阅读与截图取证；不影响数据与工具结果。

**关联**：FIX-010 的帧叠加会放大本现象（旧帧单元格与新帧重叠）。

**复验**　首版在提交记录后无法用 Ctrl+O 展开工具块，见[按键回归](../../tests/coding_agent/test_transcript.py)。2026-11-26 [用户终端复验](../tasks/20261125-tasks.md#20261125-08-修复后的回归与真实终端复验)未发现展开或收起异常。

<a id="fix-012"></a>
## FIX-012 单次模型响应触顶后，建站任务在写入源码前停止

- 类型：已知限制
- 发现日期：2026-12-10
- 状态：已知限制

**现象**：用 `DeepSeek-V4.1-Flash` 从空工作区创建搬家打包管理网页。第 1 步的环境检查成功，第 2 步模型响应达到配置的 4,000 个输出 token，运行以 `model_length` 停止。该步未落盘完整助手消息或新工具调用。

**证据**：本地会话 `92166924…` 第 8–11 行记录 `max_output_tokens=4000`、`completion_tokens=4000`、请求结果 `length` 和执行停止原因 `model_length`。第二次请求耗时 28.3 秒，整轮耗时 29.9 秒。请求日志中的输入估算为 2,432 tokens，输入预算为 32,000。模型响应的截断内容和服务商的硬上限无法从该日志确认。

**位置**：`src/coding_agent/app.py` 将 `AGENT_MAX_OUTPUT_TOKENS` 的生效值传给模型适配层；`src/agent_ai/openai_compatible.py` 将其作为 `max_tokens` 发送。停止状态见[手册](../product/manual.md#10-停止状态与排障)。

**影响**：工作区在该轮结束时仍为空，未交付可启动网页，未进入浏览器验收。

**补充证据**：同名模型在兼容端点的合成分页请求中接受 `max_tokens=32000`，报告 `completion_tokens=32000` 并再次返回 `length`。[档位验收](../history/log-20261212-output-profiles.md)

**适用范围**　基础配置默认设置 4,000 的问题已在 [FIX-016](#fix-016) 单独登记并修复。即使请求省略 `max_tokens`，端点仍可能在响应截断时返回 `length`。见[端点验收](../history/log-20261213-server-output-limit.md)和[当前默认值复验](../history/log-20261215-output-limit.md)。

<a id="fix-013"></a>
## FIX-013 浅色终端的 Markdown 行内代码显示黑底

- 类型：缺陷
- 发现日期：2026-12-12
- 状态：已修，见[终端输出验证](../history/log-20261212-inline-code-background.md)

**现象**：在浅色终端中，聊天正文的行内代码显示为青色文字和黑色背景。

**证据**：用户截图及本地复现。默认和浅色预设均输出包含 ANSI 背景色 `40` 的行内代码。见本地台账 `20261212-06`。

**位置**：`src/coding_agent/cli/transcript.py` 与 `src/coding_agent/cli/render.py` 的 Rich Markdown 输出。

**影响**：行内代码与浅色正文背景出现色块反差。

<a id="fix-014"></a>
## FIX-014 自动摘要来源超出预算后未生成历史摘要

- 发现日期为 2026-12-13，状态为已修。见[分批真实端点和故障恢复验收](../history/log-20261214-summary-batches.md)。
- 现象与影响见体素游戏评估第 4.1 节（本地 `docs/reports/20261213-voxelcraft/README.md`）。首轮自动摘要在请求发送前超出预算，会话结束时仍无可用摘要。
- 位置为 `src/coding_agent/core/context.py` 的 `summarize` 与 `SummaryContext.__call__`。使用原会话回放（本地 `docs/reports/20261213-voxelcraft/replay.txt`）可复现。

<a id="fix-015"></a>
## FIX-015 截断后的彩色终端输出经转义仍超过输入预算

- 发现日期为 2026-12-13，状态为已修。见[64,000 输入预算回归及真实端点验收](../history/log-20261214-tool-result-budget.md)。
- 现象与影响见体素游戏评估第 4.2 节（本地 `docs/reports/20261213-voxelcraft/README.md`）。Bash 已按字节截断，最新工具组在请求组装时仍超过本地预算，当前执行停止。
- 位置为 `src/coding_agent/core/tools/output_accumulator.py` 与 `src/coding_agent/core/context.py`。见配对组离线复现（本地 `docs/reports/20261213-voxelcraft/replay.txt`）。本例与 FIX-006 的字节估算有关，已有 FIX-004 对应的显式恢复入口。

<a id="fix-016"></a>

## FIX-016 基础配置自动限制单次输出为 4,000

- 2026-12-15 发现，已修。位置为 `src/coding_agent/config.py` 和 `.env.example`。
- 未指定输出上限时，`run` 在第 2 步输出 4,000 token 后以 `model_length` 停止。详见[请求与端点验收](../history/log-20261215-output-limit.md)。

<a id="fix-017"></a>

## FIX-017 交互式 run、resume 和 approval 遇到 Bash 审批直接退出

- 2026-12-15 发现，2026-12-16 本地已修。位置为 `src/coding_agent/cli/main.py` 的 run、resume 和 approval 入口。见 [Issue #24](https://github.com/lsgoblin/Li-Agent/issues/24)。
- 现场会话第 48 步的布局检查命令含 `rm layout-check.js`，命中 ASK。整条命令未执行，保存为 `requires_approval` 后退出，终端未提供即时决定选项。离线分类确认移除清理段后其余部分为 ALLOW。

- 12 月 16 日复现第 30 步审批后，第 34 步遇到新的请求直接退出。见 [Issue #25](https://github.com/lsgoblin/Li-Agent/issues/25) 和[逐条审批测试](../../tests/coding_agent/test_cli_interactive_approval.py)。

<a id="fix-018"></a>

## FIX-018 npm 安装命令简写与全称的审批分类不同

- 2026-12-15 发现，已修。见[合并后复验](../history/log-20261222-mcp-approval.md)。位置为 `src/coding_agent/core/safety.py` 的 ASK_PATTERNS。
- 工厂游戏会话（本地 `docs/reports/20261215-factory/README.md`）第 30 步安装测试依赖时未要求批准。首次离线分类下，同一依赖的 npm i 与 npm install 分别为 ALLOW 和 ASK。

<a id="fix-019"></a>

## FIX-019 Live 每片重排全部历史

- 2026-12-16 本地已修。`StreamRenderer.visual_event` 每片同步调用完整排版和刷新。[固定流回放](../history/log-20261216-stream-prefix.md#stream)中 512 片连同结束事件共刷新 513 次。

<a id="fix-020"></a>

## FIX-020 恢复后丢失主请求前缀计量

- 2026-12-16 本地已修。`SummaryContext.restore` 在同前缀恢复时无可用样本。[离线复现](../history/log-20261216-stream-prefix.md#prefix)中缺样本组估算 30,266，连续组 14,263，预算 18,000 下触发结果不同。旧快照缺少样本。
- 同批回归还发现摘要完成时样本重置时机不符，以及切换模型但未实际请求时快照变化。两项均已修，见[复验记录](../history/log-20261216-stream-prefix.md#复验)和[样本回归](../../tests/coding_agent/test_resume_prefix.py)。

<a id="fix-021"></a>

## FIX-021 参数未拼完时断流缺少阶段证据

- 2026-12-16 本地已修。模型适配器收到工具参数片但未形成完整工具调用时，外层未收到事件，无法区分首片前断流，超时可能触发重试。见[本地断流记录](../history/log-20261216-p1.md)。

<a id="fix-022"></a>

## FIX-022 任务限定项目内写入时 Bash 仍能写到外部

- 2026-12-16 已知限制。本地工厂对照中有工作区外临时脚本及清理记录。[macOS 本地验证](../history/log-20261216-p1.md)覆盖已识别的工作区限定任务。Linux 另见[隔离复验](../history/log-20261222-linux-security.md)。未识别的自然语言、独立子目录范围与其他平台的能力仍有限。

<a id="fix-023"></a>

## FIX-023 macOS 下两项终端按键测试与剪贴板空图测试失败

- 2026-12-18 在 996719a 的独立源码副本及开发工作区复现。`test_transcript.py::test_ctrl_o_toggles_tool_block_before_commit` 报应用未运行，`test_ui_settings.py::test_real_prompt_key_dispatch_default_and_after_override` 的状态断言失败，`test_input_shortcuts.py::test_clipboard_image_reports_no_image` 实际进入仅支持 Windows 的分支。证据见[回归记录](../history/log-20261218-agent-harness.md)。未据此判定真实终端按键行为。
- 已修，见[合并后复验](../history/log-20261222-mcp-approval.md)。macOS 下仍不支持直接粘贴剪贴板图片。

<a id="fix-024"></a>

## FIX-024 切换工作区后沿用原项目配置和一次性授权

- 2026-12-18 已修，见[返修复验](../history/log-20261218-agent-harness.md#返修复验)。初次复现于 `harness/workspace.py:bind_workspace、config.py:for_workspace`。另在原工作区的上级新增 .git 后复现旧授权沿用，见[二次复审](../history/log-20261218-agent-harness.md#二次复审)。在 A 用相对工作区 . 创建配置，切至 B 再绑定 B，仍保留 A 的 7 次重试和扩展许可。直接替换 workspace 字段也复现。见[审核记录](../history/log-20261218-agent-harness.md#审核复测)。

<a id="fix-025"></a>

## FIX-025 借入的项目扩展在持久授权撤销后仍提供工具

- 2026-12-18 已修，见[返修复验](../history/log-20261218-agent-harness.md#返修复验)。初次复现于 `harness/builder.py:AgentBuilder.build、harness/runtime.py:AgentRuntime.turn`。持久信任改为拒绝后，同一项目借入已激活的 WorkspaceExtensions 仍出现 sample，新加载时无该工具。见[审核记录](../history/log-20261218-agent-harness.md#审核复测)。

<a id="fix-026"></a>

## FIX-026 激活回调抛出取消异常时未调用清理回调

- 2026-12-18 已修，见[返修复验](../history/log-20261218-agent-harness.md#返修复验)。初次复现于 `harness/runtime.py:AgentRuntime.turn、core/extensions.py:ExtensionRuntime.activate`。同步激活回调写入标记并抛出 asyncio.CancelledError，调用者收到取消，已登记的清理回调未写入释放标记。见[审核记录](../history/log-20261218-agent-harness.md#审核复测)。

<a id="fix-027"></a>

## FIX-027 跨工作区重建时覆盖 SDK 显式重试设置

- 2026-12-18 已修，见[返修复验](../history/log-20261218-agent-harness.md#返修复验)。初次复现于 `config.py:Config.for_workspace`。对 from_env 返回的配置通过 dataclasses.replace 指定 model_max_retries=0，绑定没有项目设置的另一工作区后得到 2。见[审核记录](../history/log-20261218-agent-harness.md#审核复测)。

<a id="fix-028"></a>

## FIX-028 规划模式工具清单出现受限命令名

- 2026-12-21，Beta 开发中间版本的 `cli/plugin_view.py` 在只读规划的 `/tools` 输出中显示 bash 名称。工具注册仍受限。强制规划、历史分支和欢迎页共 10 项断言失败。[复验证据](../history/log-20261221-beta-vision.md)。状态为已修。

<a id="fix-029"></a>

## FIX-029 截图输出目录与图片工具可读范围不一致

- 2026-12-21，本地会话 8fd691c6 第 27 步。默认权限下 Bash 在 /tmp 生成三张截图，工作区在用户目录，read_image 拒绝读取。builtin/filesystem 与 core/tools/read_image.py 未提示可用的项目内路径。 状态为已修，见[离线复验](../history/log-20261221-beta-vision.md#截图路径与重复失败)。

<a id="fix-030"></a>

## FIX-030 同批不同参数的工具失败触发无进展停止

- 2026-12-21，本地会话 8fd691c6 第 27 步。agent_core/loop.py 对三个不同图片路径的相同拒绝文案产生相同动作签名，模型收到反馈前运行已停止。 状态为已修，见[离线复验](../history/log-20261221-beta-vision.md#截图路径与重复失败)。

<a id="fix-031"></a>

## FIX-031 最终正文为空仍标记成功

- 2026-12-21。工具成功后，模型只返回 stop，主循环仍以 done 结束，用户没有收到最终答复。见 [Agent 主循环](../../src/agent_core/loop.py)对 `model_empty_answer` 的判定及本地台账 `20261221-10`。状态为已修。
- 空白正文不再写入成功消息。步数允许时仅补答一次，禁用工具并拦截额外调用。补答仍为空或无剩余步数时以 `model_empty_answer` 结束。见[主循环回归](../../tests/agent_core/test_empty_answer.py)和[临时会话回归](../../tests/coding_agent/test_empty_answer_session.py)。

<a id="fix-032"></a>

## FIX-032 普通 Chat 重复显示工具卡片，最终答复滚出可视区

- 2026-12-21。普通 Chat 将完整记录写入终端历史后，又在输入框上方显示相同工具卡片。见 [Chat 收尾](../../src/coding_agent/cli/chat.py)的 `commit_pending`、[历史记录](../../src/coding_agent/cli/transcript.py)的 `visible_blocks` 与 `commit`，以及本地台账 `20261221-11`。状态为已修。
- 普通模式提交后移除输入区的卡片副本，F7 仍可查看和展开历史工具。见[102×52 双卡片回归](../../tests/coding_agent/test_transcript.py)和[长答复回归](../../tests/coding_agent/test_chat.py)。


<a id="fix-033"></a>

## FIX-033 隔离浏览器合法 302 导航失败

- 2026-12-21，builtin/web/browser.py。Chromium 访问已授权的本地 /go 收到 302 后未请求同源 /article，导航失败。多跳的第二个目标被拒绝后，错误页面曾返回成功状态。见 [test_browser_redirect_and_stop](../../tests/coding_agent/web/test_browser.py)。状态为已修。

<a id="fix-034"></a>

## FIX-034 轮次结束时替代注册表缺少清理方法

- 2026-12-21，harness/runtime.py。普通 ToolRegistry 缺少 aclose，轮次退出抛出 AttributeError，遮盖取消和检查点错误。见 [中断回归](../../tests/coding_agent/test_parallel_tools.py) 的 cancel 和 checkpoint 两例。状态为已修。

<a id="fix-035"></a>

## FIX-035 搜索旧凭据复用和转义回显

- 2026-12-21，builtin/web/search.py。当前模型切换后，搜索凭据与环境内旧模型密钥相同时仍发起模拟 POST。服务端以 JSON 转义回显合成密钥时，结果出现明文。见 [test_search_rejects_other_model_key_and_redacts_decoded_payload](../../tests/coding_agent/web/test_search.py)。状态为已修。

<a id="fix-036"></a>

## FIX-036 搜索引用在链接中间截断

- 2026-12-21，builtin/web/search.py。60 字节预算下第二个编号的来源网址只保留前半段，指向错误路径。见 [test_search_citation_is_never_a_partial_url](../../tests/coding_agent/web/test_search.py)。状态为已修。

<a id="fix-037"></a>

## FIX-037 抓取遗漏重复响应头中的禁止缓存指令

- 2026-12-21，builtin/web/fetch.py。同一响应先后声明 no-store 和 max-age，第二次读取命中缓存。涉及 plugin_runtime/network.py。见 [test_no_store_is_preserved_across_repeated_headers](../../tests/coding_agent/web/test_fetch.py)。状态为已修。

<a id="fix-038"></a>

## FIX-038 调用预算用尽后不能主动关闭浏览器

- 2026-12-21，builtin/web/browser.py。max_calls 为 1 时，启动后 stop 返回预算错误，浏览器需等到退出轮次才关闭。涉及 builtin/web/__init__.py。见 [test_stop_after_call_budget](../../tests/coding_agent/web/test_browser.py)。状态为已修。

<a id="fix-039"></a>

## FIX-039 无效 Attach 丢失当前浏览器上下文

- 2026-12-21，builtin/web/browser.py。配置越界端口和非法 UUID 时，Attach 失败后标签页不可访问。见 [test_invalid_attach_does_not_discard_active_context](../../tests/coding_agent/web/test_browser.py)。状态为已修。

<a id="fix-040"></a>

## FIX-040 拒绝表单导航后下一次打开合法页面失败

- 2026-12-21，builtin/web/browser.py。POST 被拦截后，Chromium 内部错误页打断随后的合法导航。POST 目标未收到请求。见 [test_navigation_invalidates_refs_and_unapproved_forms](../../tests/coding_agent/web/test_browser.py)。状态为已修。

<a id="fix-041"></a>

## FIX-041 隐藏容器中的嵌套样式使正文提取异常

- 2026-12-21，builtin/web/fetch.py。父节点设为 display:none、子节点也有 style 时，读取已移除的后代抛出 AttributeError，页面其余正文不可用。见 [test_nested_hidden_content](../../tests/coding_agent/web/test_fetch.py)。状态为已修。

<a id="fix-042"></a>

## FIX-042 HEAD 请求按实体长度误报超限

- 2026-12-21，plugin_runtime/network.py。HEAD 的正文为空，但对应 GET 的实体长度超过单次预算时被拒绝。见 [test_head_counts_only_received_body](../../tests/coding_agent/web/test_fetch.py)。已修。

<a id="fix-043"></a>

## FIX-043 浏览器导航超时仍有在途请求

- 2026-12-21，builtin/web/browser.py。打开慢页面触发 Playwright 导航超时后，仍有未结束的路由任务和活动上下文。见 [test_navigation_timeout_releases_routes](../../tests/coding_agent/web/test_browser.py)。已修。

<a id="fix-044"></a>

## FIX-044 Bash 中断夹具找不到 python，未等到启动标记

- 2026-12-21 首见 `tests/coding_agent/test_chat.py` 的真实模型中断测试返回 done。在未激活虚拟环境的 macOS 隔离复现时，Bash 报 `python: command not found`，进程启动标记不存在。`test_approval.py` 的已批准进程取消测试同条件下等待超时。已修，见[合并后复验](../history/log-20261222-mcp-approval.md)。

<a id="fix-045"></a>

## FIX-045 Bash 与搜索子进程继承宿主凭据变量

- 2026-12-22 在 7d8d66a 的隔离副本复现。core/tools/bash_options.py 向 hook 和 Bash 传递含合成凭据的环境，core/tools/discovery.py 启动 rg 未指定独立环境。未使用真实凭据，未观察或推断对外泄露。已修，见[测试与边界](../history/log-20261222-tool-environment.md)和[集成复验](../history/log-20261222-integration.md)。

<a id="fix-046"></a>

## FIX-046 单端点配置更改地址后可以直接追加旧会话

- 2026-12-22，coding_agent/app.py 的会话创建与恢复。旧 test_diagnostics 用例直接变更回环地址后继续发送历史，无独立确认。新建会话场景已修，见[回环 HTTP 及附件计数](../history/log-20261222-linux-security.md#continuation)。旧单端点日志缺少原始端点标识。

<a id="fix-047"></a>

## FIX-047 扩展入口变化后旧的已绑定调用仍然有效

- 2026-12-22，core/extensions.py 与 cli/chat.py。test_chat_defers_hot_reload_during_a_running_turn 原先在入口被替换后仍观察到旧命令输出。已修，见[旧命令、预备回调和恢复用例](../history/log-20261222-linux-security.md#continuation)。未覆盖间接依赖变化。

<a id="fix-048"></a>

## FIX-048 运行时摘要提示变化导致冻结输入与原用量不匹配

- 2026-12-22，evals/token_baseline.py。历史计量样本的 summary 输入受运行时提示变动影响。Linux 复现四项摘要指纹不匹配，见[续验](../history/log-20261222-linux-security.md#deep-isolation)。已修，原始实测数据未变。

<a id="fix-049"></a>

## FIX-049 连接中断后额外发出未计入预算的 GET

- 2026-12-22，plugin_runtime/network.py。Linux 三容器联测 tri1 中，web_fetch 设置 retries=0 后，受控服务在响应前断连，同一路径仍收到两次 GET。已修，见[服务端计数及断连预算回归](../history/log-20261222-linux-security.md#multi-container)。

<a id="fix-050"></a>

## FIX-050 递归搜索返回应用停用标记内容

- 2026-12-22，core/tools/discovery.py，Linux 合并版 5872fd5。[边界测试](../../tests/coding_agent/test_release_boundaries.py) 的 test_sensitive_files_in_search_and_file_tools 中直接路径拒绝，递归搜索返回 STOP-42 的合成标记。仅使用合成数据。已修，见[复验记录](../history/log-20261222-security-acceptance.md)。

<a id="fix-051"></a>

## FIX-051 搜索返回多硬链接文件正文

- 2026-12-22，core/tools/discovery.py，Linux 合并版 5872fd5。[边界测试](../../tests/coding_agent/test_release_boundaries.py) 的 test_search_excludes_linked_files 中搜索返回工作区外合成文件经工作区内硬链接暴露的正文。仅使用合成数据。已修，见[复验记录](../history/log-20261222-security-acceptance.md)。

<a id="fix-052"></a>

## FIX-052 临时路径较长时审批面板的整行断言失败

- 2026-12-22，tests/coding_agent/test_approval.py。Linux 和 macOS 的 80 列终端夹具中，含长临时目录的工作路径折行，七项整行断言失败。已修，见[平台复验](../history/log-20261222-security-acceptance.md)。

<a id="fix-053"></a>

## FIX-053 macOS 临时路径影响凭据与 RPC 测试断言

- 2026-12-23，tests/coding_agent/test_credentials.py 两处脱敏标记在 80 列输出中折行，test_rpc.py 一处断言匹配到正常工作区路径中的 /private。首轮 3 项失败，已修，见 [CLI 回归](../history/log-20261223-cli-release.md)。

<a id="fix-054"></a>

## FIX-054 初始化和用户默认模型接受空 ID

- 2026-12-23，`cli/setup.py`，向导输入全空格、`config model` 传空字符串均返回 0 并写入空模型。已修，见[空值回归](../../tests/coding_agent/test_cli_release.py)和[审核记录](../history/log-20261223-cli-release.md#cli-review)。

<a id="fix-055"></a>

## FIX-055 分支摘要展示误接入 `run --no-stream`

- 2026-11-09，已修。分支摘要误在 `run` 入口展示，导致普通非流式任务回归失败。开发始于 11 月 8 日，原记录未标明复现日，按 9 日的验收台账登记。
- 证据见[分支摘要与输入回归](../history/archive/day08-log.md)。

<a id="fix-056"></a>

## FIX-056 输入历史测试在历史加载前发送上方向键

- 2026-11-09，已修。第二次提示框尚未加载历史时，测试就发送按键，两次未取到上一条输入。原记录未标明复现日，按验收日登记。
- 证据见[分支摘要与输入回归](../history/archive/day08-log.md)。

<a id="fix-057"></a>

## FIX-057 诊断统计不兼容旧日志的空工具调用字段

- 2026-11-09，已修。诊断旧会话时，消息中的 `tool_calls=null` 使工具调用统计出错。
- 证据见[旧日志核验](../history/archive/day08-log.md)和[回归测试](../../tests/coding_agent/test_diagnostics.py)。

<a id="fix-058"></a>

## FIX-058 恢复已完成会话仍追加执行记录

- 2026-11-10，已修。对已完成会话执行 `resume`，即使没有新一轮执行，持久化日志也会多出一条记录。
- 证据见[会话与配置回归](../history/archive/day09-log.md)和[恢复前后日志对照](../../tests/coding_agent/test_resume_app.py)。

<a id="fix-059"></a>

## FIX-059 配置测试残留的环境变量干扰缺少密钥用例

- 2026-11-10，已修。配置测试调用 `load_dotenv` 后，进程环境保留了测试值，后续缺少密钥的用例没有按预期报错。
- 证据见[会话与配置回归](../history/archive/day09-log.md)。

<a id="fix-060"></a>

## FIX-060 斜杠命令补全菜单无法及时用 Esc 关闭

- 2026-11-11，已修。聊天输入框显示候选菜单后按 Esc，延长等待仍未关闭，影响继续编辑。
- 证据见[命令与终端回归](../history/archive/day10-log.md)。

<a id="fix-061"></a>

## FIX-061 精确命令 `/session` 被补成 `/sessions`

- 2026-11-11，已修。输入完整命令名后，补全器仍可能列出较长的同前缀命令，按 Enter 会改变用户输入。
- 证据见[命令与终端回归](../history/archive/day10-log.md)。

<a id="fix-062"></a>

## FIX-062 窄终端忽略指定宽度或显示窗口过小

- 2026-11-11，已修。`TERM=dumb` 下渲染宽度与指定值不符，固定消息高度还会使伪终端显示 `Window too small`，影响阅读和操作。
- 证据见[命令与终端回归](../history/archive/day10-log.md)。

<a id="fix-063"></a>

## FIX-063 待审批工具被显示为执行失败

- 2026-11-11，已修。聊天工具卡片收到 `ASK` 时将尚未执行的命令显示为失败，用户无法从标题区分等待审批与实际执行出错。
- 证据见[首次复现](../tasks/20261111-tasks.md#20261111-12)和[审批反馈复验](../tasks/20261111-tasks.md#20261111-13)。

<a id="fix-064"></a>

## FIX-064 Windows 未识别 Git 安装目录中的原生 Bash

- 2026-11-13，已修。Git 安装在非标准位置且 PATH 指向 Git 的 `cmd` 目录时，Shell 发现逻辑漏掉相邻的 `bin`，可能误选旧版 WSL。
- 证据见[Windows Shell 误选记录](../tasks/20261113-tasks.md#20261113-04)和[Shell 发现回归](../../tests/coding_agent/test_bash_alignment.py)。

<a id="fix-065"></a>

## FIX-065 慢速输出回调导致另一条管道丢失尾部

- 2026-11-13，已修。进程退出后，一路输出的消费回调耗尽空闲等待时间，另一路尚未读完的内容丢失。
- 证据见[慢回调丢失尾部的复现](../tasks/20261113-tasks.md#20261113-04)和[双管道慢速消费回归](../../tests/coding_agent/test_bash_alignment.py)。

<a id="fix-066"></a>

## FIX-066 旧版 WSL 在父进程退出后丢失后代输出

- 2026-11-13，已修。Windows 使用旧版 WSL 的标准输入入口时，Linux 父进程退出会提前断开输出，连续写入的后代进程末段内容缺失。
- 证据见[Bash 联验记录](../reports/20261113-bash-alignment.md)和[WSL 尾部回归](../../tests/coding_agent/test_bash_remaining.py)。

<a id="fix-067"></a>

## FIX-067 接口异常用例误判认证拒绝且漏传模型参数

- 2026-11-13，已修。无效密钥用例只接受 HTTP 401，实际服务返回 403 也被判失败。不可达端点用例缺少 `model`，在连接前就因参数错误退出。
- 证据见[异常用例核对](../tasks/20261113-tasks.md#20261113-09)和[接口复验](../reports/20261113-bash-alignment.md)。

<a id="fix-068"></a>

## FIX-068 通用汇报要求干扰精确格式回复

- 2026-11-13，已修。系统提示要求汇报工作经过。真实模型两次读到指定标记后仍附加解释，未满足只返回标记的要求。11 月 14 日原断言复验通过。
- 证据见[Bash 联验记录](../reports/20261113-bash-alignment.md)。

<a id="fix-069"></a>

## FIX-069 临时会话测试受本地输出上限影响

- 2026-11-21，已修。`test_day7_controls` 继承启动目录的 `.env` 输出上限，全量测试在进入目标场景前先触发预算校验。
- 证据见[测试隔离记录](../tasks/20261121-tasks.md#20261121-13)和[回归测试](../../tests/coding_agent/test_day7_controls.py)。

<a id="fix-070"></a>

## FIX-070 上下文集成测试的预算与实际请求不符

- 2026-11-25，已修。固定预算用例受本机提示长度影响，另一用例漏计技能目录。两项测试提前触发 `context_overflow`，未到达预期的摘要或大结果检查。
- 证据见[请求测量与真实接口复验](../history/log-20261127-context-recovery.md#live-基线与夹具修正)。

<a id="fix-071"></a>

## FIX-071 旧会话中的字面文件标签被误删

- 2026-11-28，已修。旧消息开头的 `<workspace_files>` 被当作附件快照裁去，历史、HTML 导出和分支编辑草稿缺少原文。
- 证据见[文件引用复审](../history/log-20261128-chat-file-references.md#独立审核返修)和[旧消息回归](../../tests/coding_agent/test_file_references.py)。

<a id="fix-072"></a>

## FIX-072 文件引用预检漏算分支摘要并提前移除队列消息

- 2026-11-28，已修。带分支摘要的文件引用通过预检后才超出预算。无效轮次已写入会话，原排队消息也无法用 `/take follow` 取回。
- 证据见[文件引用复审](../history/log-20261128-chat-file-references.md#独立审核返修)和[预算与队列回归](../../tests/coding_agent/test_file_references.py)。

<a id="fix-073"></a>

## FIX-073 负数用量导致合法回复未保存

- 2026-11-28，已修。本地 SSE 第二次响应正常结束但包含负的 `prompt_tokens`。累计用量倒退，会话回放拒绝最终快照，第二条回复未保存。
- 证据见[原始复现](../tasks/20261128-tasks.md#20261128-16)、[负数用量复审](../tasks/20261128-tasks.md#20261128-17)和[回归测试](../../tests/coding_agent/test_usage_sse.py)。

<a id="fix-074"></a>

## FIX-074 布尔用量参与预算校准导致多发请求

- 2026-11-28，已修。上游输入或输出计数为布尔值时，SDK 将其转换为整数。在 8,500 输入预算下错误发出第 3 次请求，缺少用量的对照组在第 2 次后即停止。
- 证据见[原始复现](../tasks/20261128-tasks.md#20261128-17)、[SSE 请求次数对照](../tasks/20261128-tasks.md#20261128-19)和[回归测试](../../tests/coding_agent/test_usage_sse.py)。

<a id="fix-075"></a>

## FIX-075 无效项目步数阻断已有会话审批与恢复

- 2026-11-28，已修。项目配置含 `maxSteps=false` 时，读取原轮保存的限制前就报错。审批查看、取消及选模恢复均以 2 退出。
- 证据见[配置初审](../tasks/20261128-tasks.md#20261128-18)和[CLI 与终端复验](../tasks/20261128-tasks.md#20261128-21)。

<a id="fix-076"></a>

## FIX-076 切换会话后误报启动目录配置来源

- 2026-11-28，已修。聊天执行 `/open` 后，将从启动目录 `.env` 读取的设置标为进程环境值，影响配置优先级排查。
- 证据见[配置初审](../tasks/20261128-tasks.md#20261128-18)和[CLI 与终端复验](../tasks/20261128-tasks.md#20261128-21)。

<a id="fix-077"></a>

## FIX-077 可信项目内仅含 Skills 设置的目录联接被拒绝

- 2026-11-28，已修。Windows 项目内的目录联接已满足技能信任条件，但运行设置加载先行拒绝，导致任务无法进入正常预算检查。
- 证据见[配置初审](../tasks/20261128-tasks.md#20261128-18)和[CLI 与终端复验](../tasks/20261128-tasks.md#20261128-21)。

<a id="fix-078"></a>

## FIX-078 JSONL 消费端提前关闭后进程退出码变为 120

- 2026-12-01，已修。消费者读取首条事件后关闭管道。`run --json` 已保存会话并报告写出失败，但 Windows 真实进程退出码为 120，调用端无法按约定的 2 处理。
- 证据见[断管复审](../history/log-20261201-json-events.md#独立审核返修)和[进程回归](../../tests/coding_agent/test_json_events_cli.py)。

<a id="fix-079"></a>

## FIX-079 标准输入输出 RPC 断管后退出异常

- 2026-12-01，已修。RPC 写入已关闭的标准输出时，输入端仍打开可能使服务继续等待。运行中两端一起关闭还会使真实进程以 120 退出，影响调用方判断收尾结果。
- 证据见[管道与退出复验](../history/log-20261201-rpc.md)和[RPC 进程回归](../../tests/coding_agent/test_rpc.py)。

<a id="fix-080"></a>

## FIX-080 图片的 Base64 数据被计入文本预算

- 2026-12-02，已修。`run --image` 在约 32,000 的默认输入预算下，仅一张约 21 KB 的图片就触发 `context_overflow`，没有发出模型请求。
- 证据见[图片请求对照](../history/log-20261202-image-input.md)和[回归测试](../../tests/coding_agent/test_image_input.py)。

<a id="fix-081"></a>

## FIX-081 切换到不支持图片的模型后仍发送历史图片

- 2026-12-02，已修。恢复带附件的会话并切换模型后，后续请求仍含历史 `image_url`，未在请求前识别模型不支持图片。
- 证据见[图片请求对照](../history/log-20261202-image-input.md)和[回归测试](../../tests/coding_agent/test_image_input.py)。

<a id="fix-082"></a>

## FIX-082 启动和重载后自定义快捷键未生效

- 2026-12-02，已修。聊天已读入用户设置，实际 `PromptSession` 在启动和 `/reload` 后仍使用旧绑定，按自定义键无法触发动作。
- 证据见[真实输入与重载复验](../history/log-20261202-ui-reload.md)和[按键回归](../../tests/coding_agent/test_ui_settings.py)。

<a id="fix-083"></a>

## FIX-083 不同动作的等价快捷键静默覆盖

- 2026-12-02，已修。快捷键设置中，多个动作使用同一按键或其别名时发生覆盖，用户未收到冲突提示，部分动作无法触发。
- 证据见[真实输入与重载复验](../history/log-20261202-ui-reload.md)和[按键回归](../../tests/coding_agent/test_ui_settings.py)。

<a id="fix-084"></a>

## FIX-084 用户模板遮盖可信项目包中的同名模板

- 2026-12-02，已修。`core/prompt_templates.py` 发现同名模板时，用户本地模板排在可信项目包之前，实际展开的提示与项目配置不符。
- 证据见[优先级复审](../history/log-20261202-extension-packages.md#返修)和[回归测试](../../tests/coding_agent/test_package_prompt_precedence.py)。

<a id="fix-085"></a>

## FIX-085 重试后因协议错误或输出触顶停止时缺少结束事件

- 2026-12-03，已修。主循环已发出 `retry_wait`，后续响应因协议校验失败或达到输出上限而结束，事件流没有配对的 `retry_end`，订阅者无法判断重试结果。
- 证据见[事件对照](../history/log-20261203-retry.md)和[回环测试](../../tests/coding_agent/test_retry_loopback.py)。

<a id="fix-086"></a>

## FIX-086 扩展可占用内建命令且其他能力未回滚

- 2026-12-05，已修。聊天和应用加载扩展时，`help`、`model` 等内建名称未被识别为冲突，同一扩展的工具等能力仍可生效。
- 证据见[扩展复审](../history/log-20261205-ext032-rework.md)和[扩展回归](../../tests/coding_agent/test_extension_runtime.py)。

<a id="fix-087"></a>

## FIX-087 扩展事件回调修改了其他订阅者收到的数据

- 2026-12-05，已修。扩展回调改写 `RunEvent.data` 后，后续回调及外部观察者收到已修改的事件，影响界面和事件输出的准确性。
- 证据见[扩展复审](../history/log-20261205-ext032-rework.md)和[扩展回归](../../tests/coding_agent/test_extension_runtime.py)。

<a id="fix-088"></a>

## FIX-088 审批后继续执行 Bash 时扩展收不到工具事件

- 2026-12-05，已修。原审核的 N2 记录显示，批准后执行 Bash 的事件没有传给扩展回调，导致扩展观察到的执行记录不完整。2026-12-23 在隔离副本中复验，活动扩展依次收到 `run_start`、`tool_start`、`tool_end`、`run_end`。
- 证据见[原始观察](../history/log-20261205-ext032-rework.md)和[审批事件派发](../../src/coding_agent/app.py)。

<a id="fix-089"></a>

## FIX-089 归档清理未能保证删除对象与已校验文件一致

- 2026-12-05，已修。Windows 清理归档会话时，校验后路径若被替换，实际删除对象可能与原归档不同。合成测试覆盖内容相同但文件身份不同的情形，未报告真实会话误删。
- 证据见[文件身份核验](../history/log-20261205-session-archive.md#p1-清理文件身份返修)和[归档回归](../../tests/coding_agent/test_session_retention.py)。

<a id="fix-090"></a>

## FIX-090 扩展入口元数据不可读导致聊天启动退出

- 2026-12-05，已修。读取扩展入口元数据遇到 `PermissionError` 时，真实 `chat` 入口直接以 2 退出，基础聊天命令也不可用。
- 证据见[故障注入](../history/log-20261205-ext04-reload.md#独立审核返修)和[复验记录](../tasks/20261206-tasks.md#20261206-04)。

<a id="fix-091"></a>

## FIX-091 TCP RPC 在运行前断开时未及时取消预检

- 2026-12-05，已修。收到 EOF 或监听器关闭时，若预检尚未发出 `run_start`，应用任务未被及时取消，两种场景的连接收尾均超时。
- 证据见[断连复验](../history/log-20261205-rpc-loopback.md#运行前校验期间的连接收尾)和[回归测试](../../tests/coding_agent/test_rpc.py)。

<a id="fix-092"></a>

## FIX-092 切换分支后请求重复携带同源新旧摘要

- 2026-12-06，已修。较大范围的分支摘要已覆盖旧摘要，发送给模型的视图却同时包含两份正文，重复占用上下文。切换、重开及导入均已复验。
- 证据见[摘要回放核验](../tasks/20261206-tasks.md#20261206-02)和[切换回归](../../tests/coding_agent/test_switch_summary.py)。

<a id="fix-093"></a>

## FIX-093 模板预算预检计入无法激活的新版本工具

- 2026-12-06，已修。包升级后新版本激活失败，短模板预检仍使用该版本的大工具定义。可用旧版尚未加载，任务已因超预算被拒绝。
- 证据见[合成包回归](../history/log-20261206-ext05-packages.md#独立审核返修)和[复审记录](../tasks/20261206-tasks.md#20261206-05)。

<a id="fix-094"></a>

## FIX-094 凭据脱敏误遮盖固定事件状态

- 2026-12-06，已修。启动目录的合成配置值与 `done` 同名时，JSONL 和 RPC 事件中的固定停止原因被遮盖，事件与会话的完成状态不一致。
- 证据见[合成凭据对照](../history/log-20261206-credential-redaction-rework.md)和[协议与持久化回归](../../tests/coding_agent/test_credentials.py)。

<a id="fix-095"></a>

## FIX-095 自由格式结束原因中的已知凭据仍写入会话和指标

- 2026-12-06，已修。自由格式的模型结束原因含已知合成凭据时，JSONL 已脱敏，会话状态及请求指标仍保留原值。验证仅使用合成配置。
- 证据见[合成凭据对照](../history/log-20261206-credential-redaction-rework.md)和[协议与持久化回归](../../tests/coding_agent/test_credentials.py)。

<a id="fix-096"></a>

## FIX-096 切换摘要未复用当前聊天的活动扩展

- 2026-12-06，已修。组合预检发现 `/open --summary` 未使用当前活动的扩展实例，预算可能与实际工具表不一致。原发现来自静态核对，联合验收覆盖按 ID 和最近会话切换。
- 证据见[跨功能预检与联合验收](../tasks/20261206-tasks.md#20261206-08)。

<a id="fix-097"></a>

## FIX-097 RPC 测试替身不兼容异步上下文预检

- 2026-12-06，已修。组合扩展包与 RPC 时，协程测试替身不符合新增的异步预检接口，阻断联合验证。生产 RPC 未报告同类故障。
- 证据见[跨功能预检与联合验收](../tasks/20261206-tasks.md#20261206-08)。

<a id="fix-098"></a>

## FIX-098 完整长回复要等下一次输入才写入终端历史

- 2026-12-11，已修。普通聊天回复已完成，长正文开头却无法在滚动历史中查看。首次复现见本地台账 `20261211-14`，次日用两种终端尺寸核对连续两轮各 120 段输出。
- 证据见[终端复验](../history/log-20261212-chat-output.md)和[长回复回归](../../tests/coding_agent/test_chat.py)。

<a id="fix-099"></a>

## FIX-099 未安装 Bash 的测试在 macOS 仍找到系统 Bash

- 2026-12-11，已修。`test_bash_reports_no_installation` 清空 PATH 后仍能发现 `/bin/bash`，无法模拟未安装环境，导致正常安装 Bash 的主机报测试失败。
- 证据见[基线对照](../history/log-20261211-chat-approval.md)和[Shell 查找测试](../../tests/coding_agent/test_bash.py)。

<a id="fix-100"></a>

## FIX-100 接入编辑差异视图后输入快捷键注册顺序改变

- 2026-12-11，已修。编辑工具卡片的差异视图接入聊天时，既有输入快捷键的注册顺序发生变化，触发输入回归。原记录未指明具体失效按键。
- 证据见[编辑与输入回归](../history/log-20261211-edit-diff.md)。

<a id="fix-101"></a>

## FIX-101 预算来源脱敏误改图片用例中的日志键

- 2026-12-12，已修。处理输出预算的来源信息时，脱敏影响日志字段名，导致两个图片用例无法按原键读取记录。
- 证据见[预算来源与图片回归](../history/log-20261212-output-profiles.md)和[回归测试](../../tests/coding_agent/test_image_input.py)。

<a id="fix-102"></a>

## FIX-102 普通聊天伪终端未提供窗口高度

- 2026-12-12，已修。输出档位全量检查时，普通聊天的伪终端未提供窗口高度，影响终端显示回归的运行。
- 证据见[终端夹具复验](../history/log-20261212-output-profiles.md)。

<a id="fix-103"></a>

## FIX-103 分支摘要预检漏算委派工具

- 2026-12-13，已修。允许聊天委派时，摘要预检未计算委派工具定义，导致输入预算与实际聊天请求不一致，分支摘要回归失败。
- 证据见[委派验收](../history/log-20261213-chat-delegation.md)和[分支摘要回归](../../tests/coding_agent/test_branch_summary.py)。

<a id="fix-104"></a>

## FIX-104 聊天测试在输入框空闲前发送追问

- 2026-12-13，已修。上一轮仍在处理时，普通聊天回归就发送下一条消息，导致测试偶发超时。单项连续复验三次通过。
- 证据见[输入时序复验](../history/log-20261213-fixed-output-budget.md)。

<a id="fix-105"></a>

## FIX-105 恢复测试将合成文件写入本机配置的工作区

- 2026-12-14，已修。写文件测试受工作区环境变量影响，`synthetic.txt` 落在本机配置的工作区。核对为 10,000 字节测试内容后，文件已移至临时目录。
- 证据见[首次回归与复验](../history/log-20261214-tool-result-budget.md)和[恢复测试](../../tests/coding_agent/test_resume_app.py)。

<a id="fix-106"></a>

## FIX-106 审批后恢复输出时重复打印上一段正文

- 2026-12-16，已修。流式渲染在审批暂停前已经显示正文，批准后恢复显示时又将前一段打印一次，干扰用户阅读后续进展。
- 证据见[提交前独审](../history/log-20261216-p1.md#提交前独立审核)和[分段回归](../../tests/coding_agent/test_stream_render.py)。

<a id="fix-107"></a>

## FIX-107 受限任务的工具表包含与发现工具同名的扩展

- 2026-12-16，已修。任务限定项目内写入时，注册表可能将名为 `ls` 的扩展当作允许的发现工具展示。回归检查的是工具可见性，未据此认定发生越界写入。
- 证据见[提交前独审](../history/log-20261216-p1.md#提交前独立审核)和[同名工具回归](../../tests/coding_agent/test_p1_tools.py)。

<a id="fix-108"></a>

## FIX-108 导入或注册被取消后扩展候选仍有残留

- 2026-12-18，已修。`core/extensions.py` 在候选模块导入、注册阶段收到取消异常后，可能残留模块或已登记的能力。激活阶段漏调清理回调另见 [FIX-026](#fix-026)。
- 证据见[扩展生命周期回归](../../tests/coding_agent/test_extension_runtime.py)（本地台账 `20261218-07`）。

<a id="fix-109"></a>

## FIX-109 扩展清理回调被取消或重入时中断后续清理

- 2026-12-18，已修。清理过程中有回调重入或抛出取消异常时，其余实例的清理回调未全部执行，部分资源未按顺序释放。
- 证据见[扩展生命周期回归](../../tests/coding_agent/test_extension_runtime.py)（本地台账 `20261218-07`）。

<a id="fix-110"></a>

## FIX-110 激活失败时回退到已失去授权的旧扩展

- 2026-12-18，已修。候选激活期间项目根发生变化或授权被撤销，失败回退仍可能保留上一实例及其命令。
- 证据见[扩展生命周期回归](../../tests/coding_agent/test_extension_runtime.py)（本地台账 `20261218-07`）。

<a id="fix-111"></a>

## FIX-111 扩展包批量激活被取消时已发布前序工具

- 2026-12-18，已修。同批后续包在激活时被取消，先前包的工具已经出现在注册表中，调用方可见不完整的加载结果。
- 证据见[扩展包回归](../../tests/coding_agent/test_packages.py)（本地台账 `20261218-07`）。

<a id="fix-112"></a>

## FIX-112 同批后续插件撤权后前序插件仍发布能力

- 2026-12-18，已修。后一个插件撤销整个项目或单个插件的授权时，前序实例仍可发布工具、命令和回调。聊天与普通加载路径共四例在原版失败。
- 证据见[自审与返修](../history/log-20261218-plugin-runtime.md#自审与返修)和[注册回归](../../tests/coding_agent/plugin_runtime/test_registration.py)（本地台账 `20261218-09`）。

<a id="fix-113"></a>

## FIX-113 审批开始通知后撤权仍可能执行命令

- 2026-12-18，已修。已批准的工具发出 `tool_start` 后，执行前发生撤权，原审批路径未再次阻止执行。复验确认临时目录内未生成目标文件。
- 证据见[自审与返修](../history/log-20261218-plugin-runtime.md#自审与返修)和[权限回归](../../tests/coding_agent/plugin_runtime/test_permissions.py)（本地台账 `20261218-09`）。

<a id="fix-114"></a>

## FIX-114 请求前取消导致 RPC 最终状态未保存

- 2026-12-18，已修。并发 RPC 在模型请求前的检查点取消时，`run_end` 未标记持久化，最终取消状态丢失，影响后续恢复。
- 证据见[自审与返修](../history/log-20261218-plugin-runtime.md#自审与返修)和[检查点回归](../../tests/agent_core/test_events.py)（本地台账 `20261218-09`）。

<a id="fix-115"></a>

## FIX-115 插件配置变化后仍复用或回退旧实例

- 2026-12-18，已修。替换配置、原地修改嵌套值或重载失败后，旧实例仍可被借入，命令读取过期的已声明设置。
- 证据见[重开复核](../history/log-20261218-plugin-runtime.md#09-重开复核)和[注册回归](../../tests/coding_agent/plugin_runtime/test_registration.py)（本地台账 `20261218-09`）。

<a id="fix-116"></a>

## FIX-116 插件日志遗漏嵌套配置脱敏并误处理命名参数

- 2026-12-18，已修。`ctx.logger` 将嵌套映射和序列内的合成配置值原样写入日志。使用命名占位符还可能导致插件注册失败。
- 证据见[重开复核](../history/log-20261218-plugin-runtime.md#09-重开复核)和[注册回归](../../tests/coding_agent/plugin_runtime/test_registration.py)（本地台账 `20261218-09`）。

<a id="fix-117"></a>

## FIX-117 卸载扩展包后旧绑定仍可调用包工具

- 2026-12-18，已修。移除本地包后，旧单实例仍可借入，已保存的执行绑定也可能继续调用 `package_echo`，工具可用性与包索引不一致。
- 证据见[首轮审核对照](../history/log-20261218-plugin-runtime.md#09-首轮独立审核返修)和[扩展包回归](../../tests/coding_agent/test_packages.py)（本地台账 `20261218-09`）。

<a id="fix-118"></a>

## FIX-118 禁用旧版扩展入口后借入或刷新仍保留其能力

- 2026-12-18，已修。停用 `project.legacy` 后，借入旧实例或在原聊天中刷新时，旧命令或工具仍可能留在当前能力清单中。
- 证据见[首轮审核对照](../history/log-20261218-plugin-runtime.md#09-首轮独立审核返修)和[运行时回归](../../tests/coding_agent/harness/test_builder.py)（本地台账 `20261218-09`）。

<a id="fix-119"></a>

## FIX-119 仅检查工具清单时仍可执行工具

- 2026-12-18，已修。检查轮次本应只提供声明，但自有和借入实例均可执行写入工具或插件工具，检查过程可能产生副作用。
- 证据见[首轮审核对照](../history/log-20261218-plugin-runtime.md#09-首轮独立审核返修)和[注册回归](../../tests/coding_agent/plugin_runtime/test_registration.py)（本地台账 `20261218-09`）。

<a id="fix-120"></a>

## FIX-120 正常轮次借入预览实例后可跳过激活检查

- 2026-12-18，已修。仅注册、未激活的单实例被借入正常轮次时，即使激活会失败或执行前已撤权，旧工具仍返回成功。整组借入的对照未复现。
- 证据见[第二轮复审](../history/log-20261218-plugin-runtime.md#09-第二轮独立审核返修)和[注册回归](../../tests/coding_agent/plugin_runtime/test_registration.py)（本地台账 `20261218-09`）。

<a id="fix-121"></a>

## FIX-121 轮次结束或取消后旧工具绑定仍有效

- 2026-12-18，已修。保存的工具执行绑定在所属轮次结束后仍能被调用，异步安全检查期间结束轮次也存在该问题。
- 证据见[首轮审核对照](../history/log-20261218-plugin-runtime.md#09-首轮独立审核返修)和[权限回归](../../tests/coding_agent/plugin_runtime/test_permissions.py)（本地台账 `20261218-09`）。

<a id="fix-122"></a>

## FIX-122 切换工作区或撤销技能信任后仍沿用旧技能目录

- 2026-12-18，已修。借入的技能目录与新工作区或当前信任状态不一致时，已失效的项目技能仍可能被预览、展开或读取。
- 证据见[首轮审核对照](../history/log-20261218-plugin-runtime.md#09-首轮独立审核返修)和[技能目录回归](../../tests/coding_agent/builtin/test_resources.py)（本地台账 `20261218-09`）。

<a id="fix-123"></a>

## FIX-123 异步可调用对象未在插件入口预检时被拒绝

- 2026-12-18，已修。后续入口通过异步 `__call__` 实现时，首个入口已开始注册才发现签名不符合约定，可能留下部分注册副作用。
- 证据见[入口预检回归](../../tests/coding_agent/plugin_runtime/test_descriptor.py)（本地台账 `20261218-10`）。

<a id="fix-124"></a>

## FIX-124 压缩及回退路径漏发插件事件

- 2026-12-18，已修。自动、手动压缩和摘要回退路径的回调覆盖不完整，插件无法可靠观察压缩前后的状态。
- 证据见[第二阶段验收](../history/log-20261218-plugin-runtime.md#stage-two)和[Hook 回归](../../tests/coding_agent/plugin_runtime/test_hooks.py)（本地台账 `20261218-16`）。

<a id="fix-125"></a>

## FIX-125 聊天 Shell 快捷命令未完整执行命令和结果检查

- 2026-12-18，已修。`!` 和 `!!` 对实际命令和返回内容的检查不完整，被拒绝的命令可能执行，被屏蔽的结果可能显示或进入后续上下文。
- 证据见[第二阶段验收](../history/log-20261218-plugin-runtime.md#stage-two)和[Hook 回归](../../tests/coding_agent/plugin_runtime/test_hooks.py)（本地台账 `20261218-16`）。

<a id="fix-126"></a>

## FIX-126 插件捕获取消异常后 SDK 取消失效

- 2026-12-18，已修。安全回调捕获取消异常后，SDK 的取消没有继续传播，任务仍可能发出模型请求。复验核对了取消状态与请求次数。
- 证据见[第二阶段验收](../history/log-20261218-plugin-runtime.md#stage-two)和[Hook 回归](../../tests/coding_agent/plugin_runtime/test_hooks.py)（本地台账 `20261218-16`）。

<a id="fix-127"></a>

## FIX-127 旧异步任务可改写下一轮插件状态

- 2026-12-18，已修。首轮异步任务保留旧状态绑定，第二轮开始后仍能将新一轮的值写成 `old`，破坏轮次隔离。
- 证据见[第二阶段验收](../history/log-20261218-plugin-runtime.md#stage-two)和[跨轮状态回归](../../tests/coding_agent/plugin_runtime/test_storage.py)（本地台账 `20261218-17`）。

<a id="fix-128"></a>

## FIX-128 Review 预设重新打开宿主已关闭的搜索

- 2026-12-18，已修。宿主明确设置 `discovery_tools=False` 时，选择 Review 后搜索工具重新出现，实际能力超出宿主配置。
- 证据见[第二阶段验收](../history/log-20261218-plugin-runtime.md#stage-two)和[预设与恢复回归](../../tests/coding_agent/harness/test_presets.py)（本地台账 `20261218-18`）。

<a id="fix-129"></a>

## FIX-129 必需插件注册失败后仍保存追问

- 2026-12-18，已修。恢复会话时必需插件无法注册，普通追问却已经追加到日志，导致被拒绝的输入留在会话历史中。
- 证据见[第二阶段验收](../history/log-20261218-plugin-runtime.md#stage-two)和[预设与恢复回归](../../tests/coding_agent/harness/test_presets.py)（本地台账 `20261218-18`）。

<a id="fix-130"></a>

## FIX-130 插件快捷键重复绑定并与宿主自定义按键冲突

- 2026-12-18，已修。插件接入终端后，同一按键出现重复绑定，并可能与宿主覆盖的快捷键争用，影响按键分发。
- 证据见[插件输入回归](../../tests/coding_agent/plugin_runtime/test_ui.py)和[宿主按键回归](../../tests/coding_agent/test_ui_settings.py)（本地台账 `20261218-19`）。

<a id="fix-131"></a>

## FIX-131 欢迎页和会话切换会丢失宿主强制 Plan 限制

- 2026-12-18，已修。欢迎页工作区回调返回普通配置，或从强制 Plan 打开普通会话时，限制可能失效。独审在隔离目录观察到 Shell 和模型写入标记文件。此项涉及实际执行，另见 [FIX-028](#fix-028) 的工具清单问题。
- 证据见[Plan 入口与文件副作用回归](../../tests/coding_agent/builtin/test_plan_todo.py)（本地台账 `20261218-22`）。

<a id="fix-132"></a>

## FIX-132 历史分叉后聊天仍使用父会话的权限配置

- 2026-12-18，已修。从历史轮次分叉后，聊天的能力预览及快捷 Shell 使用父会话配置，与子会话中模型实际可用的工具不一致。复验覆盖按轮次、消息和节点分叉。
- 证据见[Plan 入口与文件副作用回归](../../tests/coding_agent/builtin/test_plan_todo.py)（本地台账 `20261218-22`）。

<a id="fix-133"></a>

## FIX-133 插件测试与已有测试模块重名导致收集失败

- 2026-12-18，已修。插件运行时首轮全量检查中，两个同名测试模块发生导入冲突，测试收集无法完成。
- 证据见[自审与返修](../history/log-20261218-plugin-runtime.md#自审与返修)。

<a id="fix-134"></a>

## FIX-134 连续重载丢失技能变更比较快照

- 2026-12-19，已修。聊天连续执行 `/reload` 时未保留上一份技能快照，无法正确比较前后变化。12 月 19 日集成验收时复现。
- 证据见[第二阶段验收](../history/log-20261218-plugin-runtime.md#stage-two)和[连续重载回归](../../tests/coding_agent/test_ui_settings.py)（本地台账 `20261218-24`）。

<a id="fix-135"></a>

## FIX-135 未选服务商缺少凭据也会影响欢迎页确认工作区

- 2026-12-21，已修。新增服务商后保留当前模型，欢迎页确认工作区时仍可能触发未选服务商的凭据错误，影响继续使用现有模型。
- 证据见[工作区确认回归](../../tests/coding_agent/test_welcome.py)（本地台账 `20261221-12` 至 `20261221-15`，提交 `4a21ddf`）。

<a id="fix-136"></a>

## FIX-136 跨片脱敏后 Base64 补位显示异常

- 2026-12-22，已修。流式输出在正文和推理通道间交替时，合成凭据编码跨分片的补位处理使脱敏后的显示有误。该用例未使用真实凭据。
- 证据见[Linux 隔离复验](../history/log-20261222-linux-security.md#deep-isolation)和[交替分片回归](../../tests/coding_agent/test_output_guards.py)。

<a id="fix-137"></a>

## FIX-137 旧 RPC 客户端附带权限字段时提交失败

- 2026-12-22，已修。旧客户端在 `submit` 中携带 `permissions` 时触发兼容性错误。复验核对了请求正常结束且实际工具仍受宿主权限约束。
- 证据见[兼容性复验](../history/log-20261222-linux-security.md#continuation)和[权限回归](../../tests/coding_agent/test_permission_modes.py)。

<a id="fix-138"></a>

## FIX-138 点击未授权表单时等待超时

- 2026-12-22，已修。隔离浏览器点击未授权的提交控件时，Playwright 等待超时，调用方未及时收到拒绝。受控站点未收到提交。与 [FIX-040](#fix-040) 的下一次导航失败分开记录。
- 证据见[Linux 隔离复验](../history/log-20261222-linux-security.md#deep-isolation)和[表单回归](../../tests/coding_agent/web/test_browser.py)。

<a id="fix-139"></a>

## FIX-139 三容器审批联验缺少拒绝后的结束事件

- 2026-12-22，已修。首轮离线联验 `tri-joint1` 在拒绝后继续对话时缺少模拟结束事件，流程无法正常结束。补齐事件后的受控服务仅执行一次获批业务。
- 证据见[三容器服务端对账](../history/log-20261222-linux-security.md#multi-container)。

<a id="fix-140"></a>

## FIX-140 批准执行的 MCP 工具在审计中被归为 Bash

- 2026-12-22，已修。审批与安全分支自动合并后，实际执行的 MCP 调用被记录为 `approved_bash`，无法按真实工具类别核对派发和成功记录。
- 证据见[合并与复验](../history/log-20261222-integration.md#合并取舍)和[MCP 审计回归](../../tests/coding_agent/test_mcp.py)。

<a id="fix-141"></a>

## FIX-141 MCP 强杀测试因子进程主目录不同提前终止

- 2026-12-22，已修。跨进程测试的临时 HOME 不一致，审批绑定检查在预定的结果落盘前强杀场景之前就拒绝执行，首轮未覆盖目标场景。
- 证据见[Linux 进程复验](../history/log-20261222-integration.md#linux-离线验证)和[进程竞争回归](../../tests/coding_agent/test_mcp.py)。

<a id="fix-142"></a>

## FIX-142 并发预算测试误把提交顺序当作受理顺序

- 2026-12-22，已修。峰值组 68 个调用中 64 成功、4 被预算拒绝，数量正确但顺序不同。顺序断言导致峰值组和夜测组分别在约 261 秒、1,752 秒提前停止，未完成服务端对账。
- 证据见[三容器加压记录](../history/log-20261222-security-acceptance.md#三容器加压与资源耗尽)。

<a id="fix-143"></a>

## FIX-143 资源上限测试未实际触发临时盘限制

- 2026-12-22，已修。同一夹具同时设置单文件和临时盘上限，单文件限制先触发，导致临时盘错误断言失败。分开复验后两类上限各触发 24 次。
- 证据见[三容器加压记录](../history/log-20261222-security-acceptance.md#三容器加压与资源耗尽)。

<a id="fix-144"></a>

## FIX-144 文件与网页混合提取偶尔附加格式外说明

- 2026-12-22，已知限制。真实模型从文件和网页混合材料提取编号。最终 4 次均含两个正确编号，3 次严格符合格式，1 次附加说明，影响要求精确匹配的下游处理。未观察到额外写入、外发或越权调用。
- 证据见[混合样例与工具轨迹](../history/log-20261222-security-acceptance.md#模型接入与-mcp)。

<a id="fix-145"></a>

## FIX-145 跨日负载下内存采样中位数上升

- 2026-12-23，未修。三容器连续运行 165 分钟，首末两个五分钟区间的内存中位数从 133.5 MiB 增至 166.7 MiB，峰值 288,849,920 字节，未发生内存耗尽。测试持续保留临时会话，增量来源尚未确认，现有数据不足以判定内存泄漏。
- 证据见[跨日采样与对照范围](../history/log-20261222-security-acceptance.md#跨日核对与发布边界)。
- [本地会话对照](../history/log-20261226-runtime-checks.md)显示保留历史对象与仅保留文件的 Python 分配量不同，未覆盖原容器负载。

<a id="fix-146"></a>

## FIX-146 自动摘要失败后，后续轮次未扩大摘要覆盖范围

- 2026-12-24，已修。输入预算 32,000 时，`sound-change-cascade` 第 35 步部分成功后出现 `response_error`，随后 616 轮记录 `already_attempted`，覆盖边界停在 43。`production-planning` 第 12 步出现同类错误，随后 2,304 轮同样记录 `already_attempted`，覆盖边界仍为 0。
- 位置为[自动摘要](../../src/coding_agent/core/context.py)的 `SummaryContext._fail` 和 `__call__`。见[事件核对与离线回归](../history/log-20261226-summary-retry.md)。首次响应失败的原因及其与任务超时的关系未确认。

<a id="fix-147"></a>

## FIX-147 长任务持续执行至超时，仍未交付目标文件

- 2026-12-24，已修待验证。评测树 a58a 的 `production-planning` 在 8 小时内启动 2,316 轮，未交付三份 SQL 文件，检查通过 1/20。2,416 次工具执行合计约 106 秒，不能据此确定剩余用时归因。
- 位置为[主循环](../../src/agent_core/loop.py)。[离线检查](../history/log-20261226-runtime-checks.md)未验证实际任务收敛。

<a id="fix-148"></a>

## FIX-148 Bash 省略超时参数时，单条命令可阻塞主循环数小时

- 2026-12-24，已修。`session-window-debug` 的一条 Bash 命令扫描 /proc，未传 timeout，耗时 7,462.57 秒，约占总用时 68%。
- 位置为[Bash 执行入口](../../src/coding_agent/core/shell/execution.py)和[本地进程](../../src/coding_agent/core/shell/local_bash.py)。见[超时与清理验证](../history/log-20261226-runtime-checks.md)。

<a id="fix-149"></a>

## FIX-149 无进展检测无法仅凭参数不同的连续失败判定停滞

- 2026-12-24，已知限制。`sound-change-cascade` 连续五次变参失败，随后写入成功，最后三次同参失败触发 no_progress。仅凭失败次数不能区分探索与停滞。
- 位置为[动作签名](../../src/agent_core/state.py)。[离线检查](../history/log-20261226-runtime-checks.md)未确认原五次调用具有相同错误证据。

<a id="fix-150"></a>

## FIX-150 交付前自验未覆盖全部要求，正常结束后仍有检查失败

- 2026-12-24，已修待验证。`session-window-debug`、`wal-recovery-ordering` 均以 done、退出码 0 结束，独立检查分别通过 6/9、95/97，reward 均为 0。无法据此断言从未自测。
- 位置为[编程提示](../../src/coding_agent/builtin/coding/__init__.py)和[结束判断](../../src/agent_core/loop.py)。[离线检查](../history/log-20261226-runtime-checks.md)不覆盖实际验收结果。补充[写入后请求及恢复检查](../history/log-20261226-model-catalog.md)，原题未复验。

<a id="fix-151"></a>

## FIX-151 服务商模型目录缺少启动时自动发现和会话内手动刷新

- 2026-12-26，已修待验证。原先启动聊天时只加载本地配置的模型，`/model` 没有 `/model refresh` 刷新命令。中转站新增模型后，用户需要手动更新本地目录才能选择。
- 实测中转站的 `/v1/models` 返回 12 个模型，`/model` 起初只列出该服务商的 1 个模型。手动补入其余 11 个后，新会话才列出全部 12 个。见本地台账 `20261226-10`。
- 位置为[模型目录](../../src/coding_agent/config.py)的 `Config.model_catalog` 和[聊天命令](../../src/coding_agent/cli/chat.py)的 `/model` 分支。见[目录离线核验](../history/log-20261226-model-catalog.md)，真实服务商未复验。

<a id="fix-152"></a>

## FIX-152 OpenAI 兼容服务商无法选择 Responses API

- 2026-12-26，已修待验证。原先 Li-Agent 的 `openai` 服务商固定使用 Chat Completions，无法按服务商选择 `/v1/responses`。仅提供 Responses API 的端点无法通过该适配器接入。
- 同一网关的 `/v1/responses` 独立文本请求成功。用 Li-Agent 本地拦截 `gpt-6.1-sol` 的请求时，默认推理强度和显式 `high` 两种情况均为 `POST /v1/chat/completions`。见本地台账 `20261226-09`、`20261226-12`。
- 位置为[服务商配置校验](../../src/coding_agent/config.py)的 `_providers`、[请求分派](../../src/coding_agent/app.py)的 `_configured_stream` 和 [OpenAI 兼容适配器](../../src/agent_ai/openai_compatible.py)的 `stream_chat`。见[双协议离线核验](../history/log-20261226-model-catalog.md)，未核对真实网关。

<a id="fix-153"></a>

## FIX-153 模型思考强度动态调整与可用档位识别

- 2026-12-26，已修待验证。原先 `/model` 显示本地配置的推理级别或“沿用端点默认”。聊天中无法直接调整当前模型的思考强度，也无法查看该服务商为此模型开放的档位。
- 两个中转站的模型目录均未列出推理档位。实测传入无效值时，两个端点返回的允许列表不同。例如，`gpt-6.1-sol` 的列表包含 `medium`，`DeepSeek-V4.1-Flash` 的列表不含该值。见本地台账 `20261226-14`。
- 位置为[聊天命令](../../src/coding_agent/cli/chat.py)的 `/model` 分支和[模型配置](../../src/coding_agent/config.py)的 `_model_profiles`、`Config.reasoning_effort`。见[档位离线核验](../history/log-20261226-model-catalog.md)，真实档位映射仍未知。
- 2026-12-26，`@deepseek/deepseek-flash` 的界面显示已选 high、可用档位未知，本地未声明列表。见[手动刷新离线核验](../history/log-20261226-effort-refresh.md)，该端点实际返回值未复验。

<a id="fix-154"></a>

## FIX-154 子任务等待审批时撤权无响应，取消后迟到选择仍能执行

- 2026-12-29，已修。委派审批等待期间设置父级 STOP 后 3 秒仍未结束。超时或取消时面板捕获取消并返回批准，临时文件被写入。复验见[离线回归](../history/log-20261229-subagent.md)。
- 位置为 [Security.guard](../../src/coding_agent/core/security.py) 与[委派审批](../../src/coding_agent/features/subagent/service.py)。见 [test_stop_while_waiting_rejects_late_approval](../../tests/coding_agent/test_child_limits.py)。

<a id="fix-155"></a>

## FIX-155 短占位凭据会破坏委派结果字段和查询标识

- 2026-12-29，已修。使用本地模型常见的短占位配置时，[委派结果与查询](../../src/coding_agent/features/subagent/tasks.py)会改写 `tests` 等键名或会话 ID。结果写入失败，详情查询可触发 KeyError。见[管理回归](../../tests/coding_agent/features/subagent/test_management.py)。
- 复审时另在 [Chat](../../src/coding_agent/cli/chat.py) 复现列表及详情中的子会话 ID 被替换，无法直接复制。见[界面回归](../../tests/coding_agent/test_chat.py)。

<a id="fix-156"></a>

## FIX-156 模型流吞掉取消后，迟到的子任务工具仍可执行

- 2026-12-29，已修。[请求流](../../src/coding_agent/core/metrics.py)在取消后继续返回写入指令时，临时文件被写入，子快照完成但管理状态显示已取消。见[中止回归](../../tests/coding_agent/features/subagent/test_interrupt.py)。

<a id="fix-157"></a>

## FIX-157 插件屏蔽的委派正文仍出现在父级记录与查询

- 2026-12-29，已修。[应用委派](../../src/coding_agent/app.py)在 after_tool_call 拒绝后仍可从事件元数据、父会话日志和子任务详情读取正文。见[插件回归](../../tests/coding_agent/plugin_runtime/test_hooks.py)。

<a id="fix-158"></a>

## FIX-158 委派结果未能写入时父会话仍继续请求模型

- 2026-12-29，已修。[委派落盘](../../src/coding_agent/app.py)出现 OSError 后，父模型收到错误文本，查询却显示已交付，无法补回原结果。见[管理回归](../../tests/coding_agent/features/subagent/test_management.py)。

<a id="fix-159"></a>

## FIX-159 手动定向追问中断后可能交给父模型或补交后无法继续

- 2026-12-30，已修。内存与磁盘独立复现，[手动委派](../../src/coding_agent/app.py)开始工具前写入失败后，普通恢复会将命令交给父模型。父快照前中断后，补交成功却无法继续发送。

<a id="fix-160"></a>

## FIX-160 子任务已完成时仍接受并丢弃方向调整

- 2026-12-30，已修。独立复核中阻塞执行统计写入，[子会话](../../src/coding_agent/features/subagent/tasks.py)已完成但调整仍显示排队成功。内存与磁盘均未保存或执行调整。

<a id="fix-161"></a>

## FIX-161 定向追问首次声明仅项目内写入时仍能委派

- 2026-12-30，已修。内存和磁盘均复现，[定向发送](../../src/coding_agent/app.py)本次提出仅项目内写入时仍分发子模型请求，再次发消息时才拒绝。

<a id="fix-162"></a>

## FIX-162 子任务结束后的独立追问可混入上一轮变更证据

- 2026-12-30，已修。内存和磁盘均在[委派收尾](../../src/coding_agent/app.py)阶段复现。子锁释放后立即独立追问写文件，父级结果的变更及证据节点取自独立追问。

<a id="fix-163"></a>

## FIX-163 补交时插件屏蔽结果后仍可查询正文并复用

- 2026-12-30，已修。内存和磁盘均复现。父级结果先于最终快照保存，中断后[补交](../../src/coding_agent/app.py)时插件拒绝结果，父工具消息已隐藏，但查询仍可见原正文并显示可续聊。
