# 网页工具契约

[操作手册](../product/manual.md#web-plugins)提供安装方法和配置示例。[网页插件](../../src/coding_agent/plugins/)向[工具实现](../../src/coding_agent/plugin_runtime/web_tools.py)注入宿主网络服务，并登记浏览器关闭回调。[正文与引用格式化](../../src/coding_agent/core/web_output.py)也供 MCP 使用，独立导入无需加载插件宿主。三个工具共用工具事件与会话，不依赖 MCP 或 HAR-11。

## 宿主授权

每个工具的插件 ID 为 `builtin.` 加工具名。仅信任用户设置 `webProjects[项目绝对根路径][插件 ID]` 或 SDK 的 `Config.plugin_config[插件 ID]`。SDK 指定该项时整体替代用户配置。项目文件和预设不能给这些工具授权。切换项目撤销 SDK 的旧授权。预设选择、宿主禁用、Plan、只读限制和工具白名单仍有效。

- 单项配置必须有 `enabled: true`。每轮独立读取。授权或配置变化后，旧工具拒绝发起新请求。已发出的请求无法撤回。会话已绑定插件组合，增删插件可能需要新会话。
- `domains` 和 `local_origins` 均默认为空列表。前者允许精确公网主机、`*.example.org`（不含根域）或 `*`（所有公网主机）。允许的公网主机不限端口。域名使用 ASCII，国际域名使用 Punycode。
- `local_origins` 单独列出协议、主机、显式端口。允许 localhost（固定到 127.0.0.1）、回环地址、RFC 1918 私网地址和 IPv6 ULA 的字面 IP。授权覆盖该来源的全部路径，不扩展到其他端口、协议或别名。禁止链路本地与云元数据地址。
- 仅允许无 URL 凭据的 HTTP(S)。公网解析中任一非公网地址都会拒绝整次连接。宿主把已核验的数字 IP 交给连接器，保留原 Host、SNI 和证书验证。关闭环境代理、自动重定向、自动解压和宿主 Cookie 存储，要求 identity 编码。重定向逐跳复核。跨源目标还必须在 redirect_origins 中，不允许 HTTPS 降级或从公网转到本地。发送前检查目标、请求头和正文中已知的凭据变体，专用搜索适配器的鉴权头按对应服务授权。浏览器只有 cookie_origin 精确匹配时才转发 Cookie 和 Set-Cookie。该选项不隔离网页脚本自己的存储。
- 这些约束覆盖三个内置工具。受信 Python 扩展、Bash、模型服务与 Chromium 进程自身的操作系统网络行为不在此授权机制内。隔离上下文不能替代操作系统沙箱。

## 输出与预算

每个插件分别按一次 Agent 运行轮次计数。模型只能调小单次正文上限。网页、搜索摘要、截图、控制台和网络记录均为不可信数据，不能授予权限。文字在工具结果中标注来源、风险、正文长度和截断状态，清除终端控制字符并逐行引用。提示词要求忽略其中的指令。用户指定提取格式时，提示模型只返回指定字段，避免转述干扰指令或附加说明。模型仍可能偏离格式，宿主独立执行权限检查。

| 宿主配置 | 默认 | 范围与口径 |
| --- | --- | --- |
| max_calls | 40 | 1～200 次工具调用，browser 的 stop 不计数，清理后不重置额度 |
| max_requests | 60 | 1～500 次传输尝试，含重试、跳转和子资源 |
| max_bytes | 2000000 | 1～10000000，单响应正文 |
| total_bytes | 16000000 | 1～64000000，累计读取的响应正文 |
| timeout | 10 | 1～60 秒，每次 HTTP 和浏览器操作 |
| call_timeout | 40 | 1～180 秒，单次工具调用 |
| max_tokens | 8192 | 1～65536，按正文 UTF-8 字节保守截断，避免切断码点 |

三个工具都接受可选整数 `max_tokens`，取调用值与宿主上限的较小值。来源、风险行、引用前缀和图片另由[上下文预算](context.md)计入。此处字节上限不代表服务商实际 Token 或账单。工具事件沿用 `elapsed`，结果元数据含 `elapsed_ms`、`calls`、`requests`、`received_bytes`。成功结果还含 `untrusted`、`cached`、`truncated` 和 `payload_bytes`。

## web_fetch

`web_fetch(url, format="markdown")` 只执行 GET，支持最多五次重定向。HTML 优先 article、main、主内容角色，再回退至 body。移除脚本、导航、部分隐藏节点等，将相对链接转为绝对地址。也可设 `format="text"`。支持纯文本、JSON、XML 和可选 PDF。无 JavaScript 渲染、OCR 或 CSS 布局推断。

- `retries` 默认 1，范围 0～3。只对超时、连接异常和 408、500、502、503、504 退避重试。429、证书错误、授权拒绝等直接报告。 连接在响应前断开时，传输层不自行重发。每次显式重试都重新检查授权并占用一次请求预算。
- `cache_seconds` 默认 60，范围 0～3600，0 关闭。按输入 URL 和格式复用本轮成功文本，最多 16 项，每项最多 256000 字符。合并重复的 Cache-Control 头，遵守最短的 max-age，含 Set-Cookie、private、no-store 或 no-cache 不存。
- 可选 pypdf 子进程至多处理 100 页，8 秒超时，提取输出限 256000 字节。拒绝加密、损坏、超限或无文字文件。解析子进程不构成文件系统沙箱。

## web_search

`web_search(query, limit=5)` 接受单个字符串或 1～5 项的列表，每项最多 512 字。limit 为 1～10。宿主 `concurrency` 默认 2，范围 1～5。相同查询只请求一次。保留单项失败提示和其余成功结果，按不同查询中的倒数排名求和，分数相同按输入顺序。统一为编号、标题、HTTP(S) 链接、摘要，去掉 URL 片段再去重。仅将空路径和根路径视为相同，保留非根路径的尾斜线和查询参数。截断时只保留完整行，避免引用被截断的网址。结果链接不自动打开，读取时仍需单独授权。

| provider | 唯一请求目标 | 凭据 |
| --- | --- | --- |
| duckduckgo（默认） | POST https://html.duckduckgo.com/html/ | 无用户 API Key |
| tavily | [Tavily Search](https://docs.tavily.com/documentation/api-reference/endpoint/search)，POST https://api.tavily.com/search | LI_AGENT_TAVILY_SEARCH_KEY |
| deepseek | [DeepSeek Search](https://api-docs.deepseek.com/guides/search/)，POST https://api.deepseek.com/v1/tools/search | LI_AGENT_DEEPSEEK_SEARCH_KEY |

[DDGS 的 auto 选择](https://github.com/deedy5/ddgs/blob/main/ddgs/ddgs.py)可使用多个搜索引擎。[DuckDuckGo 适配器](https://github.com/deedy5/ddgs/blob/main/ddgs/engines/duckduckgo.py)标记的 provider 是 bing，实际 POST 目标是 DuckDuckGo HTML。本实现直接通过宿主访问该 HTML 站点，不运行 DDGS 的自动选择逻辑，也无法从响应保证上游索引来源。202、403、429、挑战页、页面结构变化分别报告，禁止自动换源或转发凭据。两家 API 使用独立 Bearer 环境变量，缺失、格式无效或与当前模型、已配置服务商或旧 AGENT_API_KEY 相同时拒绝发送。解析 JSON 后对结果中的搜索密钥回显脱敏，丢弃含该密钥的链接。

## browser

每个轮次持有一个临时 Chromium 上下文。首次 open 或 new_tab 自动启动。离开轮次、取消、页面导航超时、stop 或切换启动模式会清理资源、缓存引用和日志。会话恢复只读历史，不能复活页面或引用。工具不接受原始脚本、任意选择器、用户数据目录、连接地址或下载路径。

| action | 参数与行为 |
| --- | --- |
| status / start / stop | 检测依赖与 Chromium，启动或关闭。start 支持布尔 headless，默认采用宿主 headless（默认 true）。改变模式会新建上下文 |
| attach | 只使用宿主显式给定的 attach_ws，格式为 ws://127.0.0.1:端口/devtools/browser/UUID。连接和新建上下文成功后才替换现有标签，断开时保留外部实例和原标签 |
| open / back / forward / reload | open 需要 url。对前进、后退和重载使用当前页历史 |
| snapshot | Playwright AI 模式可访问性快照，深度 24，含当次 ref |
| click / fill / press / scroll | click、fill 需要 ref，fill 另需 text（至多 4096 字）。press 需要 key，可指定 ref。scroll 的 delta 默认 600，范围 ±8000 像素 |
| screenshot | 仅图片模型，当前 1280×800 视口 PNG，复用 5 MiB、校验和、预算与历史降级。纯文本模型提示改用 snapshot |
| tabs / new_tab / switch_tab / close_tab | 新建时 url 可选，切换和关闭使用整数 tab。max_tabs 默认 6，范围 1～16 |
| console / network | 最多 50 条控制台和 100 条请求记录。网络诊断省略查询、片段、请求体和头，控制台做有限脱敏，仍可能包含站点敏感数据 |

快照、导航、切换页签会清空旧引用。操作前复核节点仍在，不按同名文本猜测替代元素。浏览器通过上下文路由交给宿主请求，关闭 Service Worker、WebSocket、直接代理回退和自动下载。默认仅 GET、HEAD、OPTIONS，页面原生表单只允许 form_urls 中的同源精确目标，地址不含查询、片段和末尾斜线。POST 还要求 allow_post 为 true、Origin 匹配、正文为 JSON 或 URL 编码，限制 256000 字节。拒绝 multipart 和剪贴板组合键。普通 GET 导航仍依据站点授权。GET 导航重定向创建新的受控导航，子资源只允许同源重定向，均至多五跳。非 GET 跳转不重放。被拦截的文档导航使用本地隔离的拒绝页结束，工具报告失败。复杂登录、依赖 WebSocket 的站点、压缩响应或多 Cookie 交互可能受限。
