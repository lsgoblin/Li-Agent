"""A turn owns a disposable Chromium context. Only the host can select a CDP endpoint."""

import asyncio
from collections import deque
from contextlib import AsyncExitStack, suppress
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
from secrets import token_hex
from urllib.parse import urlsplit

from coding_agent.host.images import image_from_bytes
from coding_agent.host.web import WebError, configured_origin, number, origin, url_parts
from coding_agent.host.web_output import Output

ACTIONS = [
    "status", "start", "stop", "attach", "open", "back", "forward", "reload", "snapshot",
    "click", "fill", "press", "scroll", "screenshot", "tabs", "new_tab", "switch_tab", "close_tab",
    "console", "network",
]
# No direct connections if a browser feature bypasses routing (including implicit localhost bypass).
DENY_PROXY = {"server": "http://127.0.0.1:0", "bypass": "<-loopback>"}
ARGUMENTS = ["--disable-background-networking", "--disable-quic", "--disable-sync",
             "--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--dns-prefetch-disable"]
REF = re.compile(r"\[ref=((?:f\d+)?e\d+)\]")
CDP_ENDPOINT = re.compile(
    r"ws://127\.0\.0\.1:([1-9][0-9]{0,4})/devtools/browser/"
    r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
)


def safe_url(url):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return parts.scheme + ":"
    return parts._replace(netloc=parts.netloc.rsplit("@", 1)[-1], query="", fragment="").geturl()[:512]


def diagnostic(text):
    text = re.sub(r"https?://\S+", "[URL]", text)
    text = re.sub(r"(?i)(?:bearer\s+|sk-|(?:token|key|password|cookie|authorization)\s*[:=]\s*).*",
                  "[redacted]", text)
    return text[:400]


class Browser:
    required = ["action"]
    properties = {
        "action": {"type": "string", "enum": ACTIONS},
        "url": {"type": "string"}, "ref": {"type": "string"}, "text": {"type": "string"},
        "key": {"type": "string"}, "delta": {"type": "integer"}, "tab": {"type": "integer"},
        "headless": {"type": "boolean"},
    }
    summary = "Control disposable Chromium tabs. Use open(url), snapshot, click/fill(ref), press(key), scroll(delta)."
    guidance = ("Use current snapshot refs only. Re-snapshot after navigation. Avoid sensitive inputs. "
                "Only attach or perform externally visible actions on explicit user request.")
    install = "uv sync --extra browser"

    def __init__(self, net):
        self.net = net
        self.stack = AsyncExitStack()
        self.context = self.page = None
        self.attached = False
        self.tabs = {}
        self.next_tab = 0
        self.refs = {}
        self.log = deque(maxlen=50)
        self.traffic = deque(maxlen=100)
        self.pending = set()
        self.redirects = {}
        self.blocked = set()

    async def close(self):
        self.refs.clear()
        self.context = self.page = None
        self.tabs.clear()
        self.redirects.clear()
        self.blocked.clear()
        self.log.clear()
        self.traffic.clear()
        pending = tuple(self.pending)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        await self.stack.aclose()
        self.attached = False

    def form_targets(self, url):
        # A CSP path ending in "/" grants its entire subtree. Only exact endpoints are valid.
        targets = self.net.options.get("form_urls", ())
        if not isinstance(targets, (list, tuple)):
            raise WebError("form_urls 必须是网址列表。")
        source = origin(url_parts(url))
        allowed = []
        for target in targets:
            parts = url_parts(target)
            if (not re.fullmatch(r"/[A-Za-z0-9._~/-]+", parts.path) or parts.path.endswith("/")
                    or set(parts.path.split("/")) & {".", ".."} or "?" in target or "#" in target
                    or not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]+)?|\[[0-9a-fA-F:]+\](?::[0-9]+)?", parts.netloc)):
                raise WebError("form_urls 需要无查询参数的精确提交地址。")
            if origin(parts) == source:
                allowed.append(target)
        return allowed

    async def route(self, route):
        """Fulfill through the pinned host transport. Never continue via Chromium's resolver."""
        task = asyncio.current_task()
        self.pending.add(task)
        req = route.request
        label = f"{req.method} {safe_url(req.url)}"
        try:
            if self.context is None or req.method not in ("GET", "HEAD", "OPTIONS", "POST"):
                raise WebError("方法未授权")
            if req.method == "POST" and self.net.options.get("allow_post") is not True:
                raise WebError("POST 未授权")
            if req.post_data_buffer and req.method != "POST":
                raise WebError("非 POST 请求不允许携带正文")
            if req.post_data_buffer and len(req.post_data_buffer) > 256_000:
                raise WebError("请求体超限")
            headers = {k: v for k, v in (await req.all_headers()).items()
                       if k in ("accept", "content-type", "origin", "cookie", "user-agent",
                                "access-control-request-method", "access-control-request-headers")}
            if headers.get("content-type", "").strip().lower().startswith("multipart/"):
                raise WebError("文件上传未授权")
            cookie_origin = self.net.options.get("cookie_origin")
            cookies = cookie_origin is not None and configured_origin(cookie_origin) == origin(url_parts(req.url))
            if not cookies:
                headers.pop("cookie", None)
            if req.method == "POST":
                if (req.url not in self.form_targets(req.url) or "origin" not in headers
                        or configured_origin(headers["origin"]) != origin(url_parts(req.url))):
                    raise WebError("POST 未授权或非同源提交")
                if headers.get("content-type", "").partition(";")[0].strip().lower() not in (
                    "application/x-www-form-urlencoded", "application/json"
                ):
                    raise WebError("提交类型未授权")
            if req.is_navigation_request():
                self.blocked.discard(req.frame)
            current = req.url
            for _ in range(6):
                res = await self.net.request(current, method=req.method, headers=headers, data=req.post_data_buffer)
                if res.status not in (301, 302, 303, 307, 308):
                    break
                if req.method != "GET" or not res.headers.get("location"):
                    raise WebError("不重放非 GET 请求或空跳转")
                target = self.net.redirect(current, res.headers["location"])
                if req.is_navigation_request():
                    # Playwright routes only the first leg of an HTTP redirect. Force a fresh
                    # navigation so the next document has the correct origin and a new check.
                    frame = req.frame
                    count = self.redirects.get(frame, 0)
                    if count >= 5:
                        raise WebError("重定向超过 5 次")
                    self.redirects[frame] = count + 1
                    dest = json.dumps(target).replace("<", r"\u003c")
                    await route.fulfill(status=200, content_type="text/html",
                                        body=f"<script>location.replace({dest})</script>")
                    self.traffic.append(f"{res.status} {label}")
                    return
                if origin(url_parts(current)) != origin(url_parts(target)):
                    raise WebError("子资源禁止跨源跳转")
                current = target
            else:
                raise WebError("重定向超过 5 次")
            if req.is_navigation_request():
                self.redirects.pop(req.frame, None)
            self.net.check()
            # Do not relay proxy, reporting, alternate service or speculative connection headers.
            response_headers = {k: v for k, v in res.headers.items()
                                if k in ("content-type", "content-language", "content-security-policy",
                                         "set-cookie", "x-content-type-options", "x-frame-options",
                                         "cross-origin-resource-policy") or k.startswith("access-control-")}
            if not cookies:
                response_headers.pop("set-cookie", None)
            # Chromium enforces this on native GET and POST forms, including script-initiated
            # submissions. Keep any policy supplied by the site as a separate conjunction.
            targets = " ".join(self.form_targets(current)) or "'none'"
            existing = response_headers.get("content-security-policy")
            response_headers["content-security-policy"] = (existing + ", " if existing else "") + "form-action " + targets
            await route.fulfill(status=res.status, headers=response_headers, body=res.data)
            self.traffic.append(f"{res.status} {label}")
        except Exception as exc:
            reason = str(exc) if isinstance(exc, WebError) else type(exc).__name__
            self.traffic.append(f"blocked {label} {reason}")
            if req.is_navigation_request():
                with suppress(Exception):
                    self.blocked.add(req.frame)
                    self.redirects.pop(req.frame, None)
                # An aborted top-level request spawns a delayed chrome-error navigation.
                # Finish with a sandboxed, inert response so it cannot race the next open.
                with suppress(Exception):
                    await route.fulfill(status=403, content_type="text/plain",
                                        headers={"Content-Security-Policy": "sandbox; default-src 'none'"},
                                        body="Navigation blocked by host policy.")
                    return
            with suppress(Exception):
                await route.abort("blockedbyclient")
        finally:
            self.pending.discard(task)

    async def block_socket(self, ws):
        self.traffic.append("blocked WebSocket")
        await ws.close()

    def track(self, page):
        if self.context is None or len(self.tabs) >= self.net.limit("max_tabs", 6, 16):
            asyncio.create_task(page.close())
            return
        self.next_tab += 1
        key = self.next_tab
        self.tabs[key] = page

        def removed():
            self.tabs.pop(key, None)
            self.redirects.pop(page.main_frame, None)
            self.blocked.discard(page.main_frame)
            if self.page is page:
                self.select(next(iter(self.tabs.values()), None))

        page.on("close", removed)
        page.on("framedetached", lambda frame: self.redirects.pop(frame, None))
        page.on("framedetached", self.blocked.discard)
        page.on("framenavigated", lambda frame: self.refs.clear() if page is self.page else None)
        page.on("console", lambda msg: self.log.append(f"{msg.type} {diagnostic(msg.text)}"))
        page.on("pageerror", lambda error: self.log.append("error " + diagnostic(str(error))))

    def select(self, page):
        self.refs.clear()
        self.page = page

    async def new_tab(self):
        if len(self.tabs) >= self.net.limit("max_tabs", 6, 16):
            raise WebError("标签页数量已达上限。")
        self.select(await self.context.new_page())

    async def start(self, attach, headless):
        from playwright.async_api import async_playwright

        endpoint = self.net.options.get("attach_ws", "")
        if attach:
            match = CDP_ENDPOINT.fullmatch(endpoint) if isinstance(endpoint, str) else None
            if not match or int(match[1]) > 65535:
                raise WebError("Attach 需要宿主显式配置测试实例的本地 CDP WebSocket。")
        if type(headless) is not bool:
            raise WebError("headless 必须是布尔值。")
        self.net.limit("max_tabs", 6, 16)
        timeout = self.net.limit("timeout", 10, 60) * 1000
        # Keep the active tabs until the replacement connection and context are ready.
        async with AsyncExitStack() as pending:
            driver = await pending.enter_async_context(async_playwright())
            if attach:
                browser = await driver.chromium.connect_over_cdp(endpoint, timeout=timeout, no_defaults=True)
            else:
                if not Path(driver.chromium.executable_path).is_file():
                    raise WebError("未安装 Chromium，请运行 python -m playwright install chromium。")
                # Chromium has no reason to inherit host tokens or proxy configuration.
                names = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP", "WINDIR", "SYSTEMROOT",
                         "USERPROFILE", "LOCALAPPDATA", "APPDATA", "LD_LIBRARY_PATH", "DISPLAY",
                         "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XAUTHORITY")
                environment = {key: os.environ[key] for key in names if key in os.environ}
                browser = await driver.chromium.launch(channel="chromium", headless=headless, chromium_sandbox=True,
                                                       env=environment, args=ARGUMENTS, timeout=timeout)
                pending.push_async_callback(browser.close)
            context = await browser.new_context(accept_downloads=False, service_workers="block", proxy=DENY_PROXY,
                                                viewport={"width": 1280, "height": 800})
            pending.push_async_callback(context.close)
            context.set_default_timeout(timeout)
            await context.route("**/*", self.route)
            await context.route_web_socket("**/*", self.block_socket)
            page = await context.new_page()
            await self.close()
            self.stack = pending.pop_all()
            self.context = context
            self.attached = attach
            self.headless = headless
            context.on("page", self.track)
            self.track(page)
            self.select(page)

    def status(self):
        if not self.context:
            return "已停止"
        if self.attached:
            return "已连接测试实例，独立上下文"
        return "已启动 · " + ("无头" if self.headless else "有头")

    async def snapshot(self):
        self.refs.clear()
        tree = await self.page.aria_snapshot(mode="ai", depth=24)
        generation = token_hex(4)

        def identify(match):
            ref = f"{generation}-{match[1]}"
            self.refs[ref] = match[1]
            return f"[ref={ref}]"

        return REF.sub(identify, tree)

    async def element(self, ref):
        if not isinstance(ref, str) or ref not in self.refs:
            raise WebError("元素引用失效，请重新 snapshot。")
        locator = self.page.locator("aria-ref=" + self.refs[ref])
        if await locator.count() != 1:
            self.refs.pop(ref, None)
            raise WebError("元素已移除或引用失效，请重新 snapshot。")
        return locator

    async def run(self, action, **kwargs):
        if "headless" in kwargs and action != "start":
            raise WebError("仅 start 可切换 headless。")
        if action not in ACTIONS:
            raise WebError("未知浏览器操作。")
        if action == "stop":
            await self.close()
            return Output(self.status(), "browser")
        if not find_spec("playwright") or not find_spec("aiohttp"):
            raise WebError(f"缺少可选依赖，请运行 {self.install}，再运行 python -m playwright install chromium。")
        from playwright.async_api import Error, TimeoutError as BrowserTimeout
        try:
            return await self.perform(action, **kwargs)
        except BrowserTimeout:
            # Timed-out navigation can leave Chromium and host HTTP routes running.
            # A failed start/attach owns a separate stack and keeps the original tabs.
            if action in ("open", "new_tab", "reload", "back", "forward"):
                await self.close()
            raise TimeoutError from None
        except Error:
            raise WebError("浏览器操作失败，检查 network、页面状态、显示环境或重新 snapshot。") from None
        except asyncio.CancelledError:
            await self.close()
            raise

    async def perform(self, action, *, url=None, headless=None, ref=None, key=None, text=None, delta=600, tab=None):
        if action == "status":
            from playwright.async_api import async_playwright
            async with async_playwright() as driver:
                installed = Path(driver.chromium.executable_path).is_file()
            info = "Chromium 可用" if installed else "请运行 python -m playwright install chromium"
            return Output(f"{self.status()} · {info}", "browser")
        if action in ("start", "attach"):
            mode = self.net.options.get("headless", True) if headless is None else headless
            if action == "start" and self.context and not self.attached and self.headless is mode:
                return Output(self.status(), "browser")
            self.net.check()
            await self.start(action == "attach", mode)
            return Output(self.status(), "browser")
        if action == "open" or (action == "new_tab" and url is not None):
            self.net.target(url)
        if not self.context:
            if action not in ("new_tab", "open"):
                raise WebError("请先 start 或 open。")
            await self.start(False, self.net.options.get("headless", True))
        elif action == "new_tab" or (action == "open" and not self.page):
            await self.new_tab()
        if action == "tabs":
            return Output("\n".join(f"{i} {'*' if p is self.page else '-'} {safe_url(p.url)}"
                                    for i, p in self.tabs.items()) or "无标签页", "browser")
        if action in ("switch_tab", "close_tab"):
            if type(tab) is not int or tab not in self.tabs:
                raise WebError("标签页不存在，请检查 tabs。")
            if action == "close_tab":
                await self.tabs[tab].close()
            else:
                self.select(self.tabs[tab])
                await self.page.bring_to_front()
            return Output(f"{action} {tab}", "browser")
        if action in ("console", "network"):
            return Output("\n".join(self.log if action == "console" else self.traffic) or "暂无记录", "browser")
        page = self.page
        if page is None:
            raise WebError("请先打开标签页。")
        if action in ("open", "new_tab", "reload", "back", "forward"):
            self.refs.clear()
            if action in ("new_tab", "open"):
                if url is not None:
                    await page.goto(url, wait_until="load")
            else:
                navigate = {"back": page.go_back, "forward": page.go_forward, "reload": page.reload}[action]
                if await navigate(wait_until="load") is None and action != "reload":
                    raise WebError("没有可用的历史页。")
        elif action == "snapshot":
            return Output(await self.snapshot(), safe_url(page.url))
        elif action == "click":
            control = await self.element(ref)
            # Give immediate feedback instead of waiting for a navigation that CSP blocks.
            # The response policy and request route remain authoritative for dynamic pages.
            form = await control.evaluate("""el => {
                const button = el.closest('button,input')
                if (!button?.form || !['submit', 'image'].includes(button.type)) return null
                return [button.hasAttribute('formaction') ? button.formAction : button.form.action,
                        button.hasAttribute('formmethod') ? button.formMethod : button.form.method,
                        button.ownerDocument.URL]
            }""")
            if form:
                endpoint, method, owner = form
                if (endpoint not in self.form_targets(owner)
                        or (method == "post" and self.net.options.get("allow_post") is not True)):
                    raise WebError("表单提交未授权。")
            await control.click()
        elif action == "fill":
            if not isinstance(text, str) or len(text) > 4096:
                raise WebError("fill 需要 text，最多 4096 字。")
            self.net.check_payload(text)
            await (await self.element(ref)).fill(text)
        elif action == "press":
            if not isinstance(key, str) or not 1 <= len(key) <= 50:
                raise WebError("press 需要 key。")
            keys = {k.casefold() for k in key.split("+")}
            if (keys & {"control", "meta", "controlormeta"} and
                    keys & {"v", "c", "x", "keyv", "keyc", "keyx", "insert"}
                    or "shift" in keys and keys & {"insert", "delete"}):
                raise WebError("浏览器不允许剪贴板快捷键。")
            if ref is not None:
                await (await self.element(ref)).press(key)
            else:
                await page.keyboard.press(key)
        elif action == "scroll":
            await page.mouse.wheel(0, number(delta, -8000, 8000, "delta"))
        elif action == "screenshot":
            if not self.net.config.image_input_supported:
                raise WebError("当前模型不支持图片，请使用 snapshot。")
            data = await page.screenshot(type="png", full_page=False)
            image = image_from_bytes(data, Path("browser.png"))
            return Output(f"截图 PNG · {len(data)} B", safe_url(page.url), [image.to_record()])
        if page.main_frame in self.redirects:
            await page.wait_for_event("load", predicate=lambda _: page.main_frame not in self.redirects)
        if page.main_frame in self.blocked or page.url.startswith("chrome-error:"):
            raise WebError("导航被拒绝或页面加载失败，请检查 network。")
        return Output(f"{action} · {await page.title()}", safe_url(page.url))
