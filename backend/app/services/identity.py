"""微信登录凭证交换。

code2session 的 secret 不能出现在 URL 和 HTTP 客户端日志里，
所以这里用自定义 transport：参数在最后一刻合并进请求 URL，
应用层看到的请求 URL 始终不含密钥。
"""

import asyncio
import unicodedata
import httpx

from app.core.config import Settings
from app.core.errors import AppError


class _CredentialTransport(httpx.AsyncBaseTransport):
    """把登录参数延迟到传输层合并，避免密钥进入日志/异常信息。"""

    def __init__(self, transport=None):
        self.transport = transport

    async def handle_async_request(self, request):
        """复制请求并合并 wechat_parameters；原请求对象保持干净。"""

        if self.transport is None:
            self.transport = httpx.AsyncHTTPTransport(retries=0)
        extensions = dict(request.extensions)
        parameters = extensions.pop("wechat_parameters")
        wire_request = httpx.Request(request.method, request.url.copy_merge_params(parameters),
                                     headers=request.headers, stream=request.stream, extensions=extensions)
        return await self.transport.handle_async_request(wire_request)

    async def aclose(self):
        if self.transport is not None:
            await self.transport.aclose()


class WechatIdentityProvider:
    """调用微信接口把一次性 code 换成 openid。"""

    def __init__(self, settings: Settings, *, transport=None):
        self.settings = settings
        self.client = httpx.AsyncClient(transport=_CredentialTransport(transport), timeout=5, follow_redirects=False)

    async def exchange(self, code: str) -> str:
        """返回 openid；配置缺失、凭证失效和上游异常分别映射为不同错误码。"""

        if (not self.settings.wechat_app_id or not self.settings.wechat_app_secret
                or not self.settings.wechat_app_secret.get_secret_value()):
            raise AppError(50302, "微信登录尚未配置", 503)
        try:
            async with asyncio.timeout(5):
                response = await self.client.get("https://api.weixin.qq.com/sns/jscode2session", extensions={"wechat_parameters": {
                    "appid": self.settings.wechat_app_id, "secret": self.settings.wechat_app_secret.get_secret_value(),
                    "js_code": code, "grant_type": "authorization_code",
                }})
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError, TimeoutError):
            raise AppError(50304, "微信登录暂时不可用，请重新获取登录凭证后重试", 503) from None
        if not isinstance(payload, dict):
            raise AppError(50304, "微信登录响应异常，请重新登录", 503)
        # 40029/40163/40226 表示 code 无效或已使用，让用户重新获取；其余按上游不可用处理。
        if payload.get("errcode") not in (None, 0):
            if payload.get("errcode") in (40029, 40163, 40226):
                raise AppError(40102, "登录凭证无效，请重新登录", 401)
            raise AppError(50304, "微信登录暂时不可用，请重新登录", 503)
        openid = payload.get("openid")
        session_key = payload.get("session_key")
        # openid 必须是干净的字符串：拒绝空白/控制字符和 dev: 前缀，
        # 防止微信侧异常数据被误当成测试身份或数据库主键。
        if (not isinstance(openid, str) or not openid.strip() or len(openid) > 255 or openid.startswith("dev:")
                or any(c.isspace() or unicodedata.category(c).startswith("C") for c in openid)
                or not isinstance(session_key, str) or not session_key.strip()):
            raise AppError(50304, "微信登录响应异常，请重新登录", 503)
        return openid

    async def aclose(self):
        await self.client.aclose()
