"""ASGI 请求护栏。

在进入路由之前完成四件事：只对敏感接口限流、限制上传体积、
限制普通 JSON 请求体大小、把未处理的异常转换成统一错误响应。
因为工作在最外层，这里必须自己读写 ASGI 消息，不能依赖 FastAPI 的请求对象。
"""

import logging
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.formparsers import MultiPartException
from app.core.config import Settings
from app.core.limiter import RateLimiter
from app.core.responses import error_response

logger = logging.getLogger(__name__)
# 出题/报告最耗 AI 额度，单独用更严格的限流；登录用宽松限流防撞库。
GENERATION_PATHS = {"/api/v1/quiz/generate", "/api/v1/report/generate"}
LOGIN_PATHS = {"/api/v1/user/login", "/api/v1/user/dev-login"}
UPLOAD_PATH = "/api/v1/knowledge/documents"


class RequestGuardMiddleware:
    """按路径选择限流策略，并在解析请求体之前完成大小检查。"""

    def __init__(self, app: ASGIApp, settings: Settings):
        self.app, self.settings = app, settings
        self.limiter = RateLimiter(settings.rate_limit_requests, settings.rate_limit_window_seconds, settings.rate_limit_max_clients)
        self.login_limiter = RateLimiter(30, 60, settings.rate_limit_max_clients)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """ASGI 入口：非 HTTP 流量直接放行，HTTP 请求按阶段包装 receive/send。"""

        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        # 上传请求不能先整体读进内存，改为边读边计数；超过 11MB 时抛解析异常，
        # 由 Starlette 的多部分解析器负责关闭临时文件。
        upload_overflow = False
        if scope["method"] in {"POST", "PUT"}:
            login_path = scope["path"] in LOGIN_PATHS and (scope["path"] != "/api/v1/user/dev-login" or self.settings.dev_login_enabled)
            limiter = self.limiter if scope["path"] in GENERATION_PATHS or scope["path"] == UPLOAD_PATH else self.login_limiter if login_path else None
            if limiter is not None:
                ip = scope["client"][0] if scope.get("client") else "unknown"
                if not limiter.allow(ip):
                    await error_response(42901, "请求较多，请稍后重试", 429)(scope, receive, send)
                    return
            # 普通请求先把 body 读全并缓存，再重放给下游；这样能在路由解析前就拒绝超大请求。
            if scope["path"] == UPLOAD_PATH:
                original_receive = receive
                received = 0
                async def limited_receive():
                    nonlocal received, upload_overflow
                    message = await original_receive()
                    received += len(message.get('body',b''))
                    if received > 11 * 1024 * 1024:
                        upload_overflow = True
                        # 多部分解析器会为这个异常关闭已打开的临时文件。
                        raise MultiPartException('Upload too large')
                    return message
                receive = limited_receive
            else:
                body = bytearray()
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    body.extend(message.get("body", b""))
                    if len(body) > self.settings.max_body_bytes:
                        await error_response(41301, "请求内容过大，请缩短后重试", 413)(scope, receive, send)
                        return
                    if not message.get("more_body", False):
                        break
                sent = False
                original_receive = receive
                # receive 只能消费一次，这里用闭包把已读出的 body 重放给 FastAPI。
                async def replay():
                    nonlocal sent
                    if not sent:
                        sent = True
                        return {"type": "http.request", "body": bytes(body), "more_body": False}
                    return await original_receive()
                receive = replay
        started = False

        # 上传超限时，下游可能还没开始响应；这里拦截 response.start，改写为 413。
        # started 用于区分“响应已发出”和“还在处理”，避免重复发送响应。
        async def track_send(message):
            nonlocal started
            if upload_overflow:
                if message["type"] == "http.response.start":
                    started = True
                    await error_response(41301,"上传请求过大，请选择 10MB 以内的文件",413)(scope,receive,send)
                return
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, track_send)
        # 未预期异常只记录类型，不记录堆栈内容，防止日志里出现用户正文或密钥。
        except Exception as exc:
            logger.error("request failed; category=%s", type(exc).__name__)
            if started:
                raise
            await error_response(50001, "服务暂时异常，请重试", 500)(scope, receive, send)
