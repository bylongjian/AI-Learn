"""登录令牌的签发与校验。

令牌使用 HS256 对称签名，声明里只放用户 id、过期时间和测试账号标记。
AI 相关接口允许匿名访问：令牌无效时 read_token 返回 None，
调用方据此按游客处理，而不是把整个请求打回 401。
"""

from dataclasses import dataclass
import time

import jwt

from app.core.config import Settings
from app.core.errors import AppError

# 固定签发者与受众，校验时一并检查，防止别的服务复用同一密钥签出的令牌。
ISSUER = "ai-learn"
AUDIENCE = "ai-learn-client"


@dataclass(frozen=True)
class Identity:
    """校验通过的调用者身份。is_test 用于隔离本地测试账号。"""

    user_id: str
    is_test: bool


def require_token_configuration(settings: Settings):
    """没有配置 JWT 密钥时，登录相关接口统一返回 503，而不是静默使用弱密钥。"""

    if not settings.jwt_secret or not settings.jwt_secret.get_secret_value():
        raise AppError(50302, "登录服务尚未配置", 503)


def create_token(settings: Settings, user_id: str, *, is_test: bool) -> str:
    """签发带过期时间、签发者、受众和测试标记的令牌。"""

    require_token_configuration(settings)
    now = int(time.time())
    # iat/exp 使用秒级时间戳；is_test 让生产环境可以拒绝测试身份。
    return jwt.encode({"sub": user_id, "iat": now, "exp": now + settings.jwt_expire_seconds,
                       "iss": ISSUER, "aud": AUDIENCE, "is_test": is_test},
                      settings.jwt_secret.get_secret_value(), algorithm="HS256")


def read_token(settings: Settings, token: str) -> Identity | None:
    """解析并校验令牌；任何非法情况都返回 None，由调用方决定匿名还是 401。"""

    if not settings.jwt_secret or not settings.jwt_secret.get_secret_value():
        return None
    try:
        claims = jwt.decode(token, settings.jwt_secret.get_secret_value(), algorithms=["HS256"],
                            issuer=ISSUER, audience=AUDIENCE,
                            options={"require": ["exp", "iat", "sub", "iss", "aud", "is_test"], "strict_aud": True})
        # PyJWT 只保证签名和必填声明，这里再收紧类型与取值范围：
        # sub 必须是纯数字用户 id，生产环境不接受 is_test 令牌。
        if (type(claims["exp"]) is not int or type(claims["iat"]) is not int
                or not isinstance(claims["sub"], str) or not claims["sub"].isascii()
                or not claims["sub"].isdecimal() or int(claims["sub"]) < 1
                or type(claims["is_test"]) is not bool
                or (settings.app_env == "production" and claims["is_test"])):
            return None
        return Identity(claims["sub"], claims["is_test"])
    # 伪造、过期、格式错误都走同一条路径，避免向调用方泄露具体失败原因。
    except (jwt.InvalidTokenError, ValueError, TypeError):
        return None
