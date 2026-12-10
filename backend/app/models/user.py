"""登录与个人资料请求模型。

所有字符串都在进入业务逻辑前完成裁剪和危险字符过滤；
头像只接受 HTTPS，且不允许带账号密码，避免前端渲染出 javascript: 等危险地址。
"""

from typing import Literal
import unicodedata
from urllib.parse import urlsplit

from pydantic import Field, field_validator

from app.models.base import StrictModel


class LoginRequest(StrictModel):
    """微信登录凭证。"""

    code: str = Field(min_length=1, max_length=256)

    @field_validator("code")
    @classmethod
    def valid_code(cls, value):
        """拒绝空白和控制字符，防止把异常内容带进微信请求。"""
        if not value.strip() or any(unicodedata.category(c).startswith("C") for c in value):
            raise ValueError("Invalid login code")
        return value


class DevLoginRequest(StrictModel):
    """本地测试账号只能是 a 或 b，避免任意字符串被当成身份。"""

    account: Literal["a", "b"]


class ProfileUpdate(StrictModel):
    """修改昵称与头像。"""

    nickname: str
    avatar_url: str = Field(max_length=500)

    @field_validator("nickname")
    @classmethod
    def clean_nickname(cls, value):
        """昵称去空白、拒绝控制字符，长度限制 1-100。"""

        if any(unicodedata.category(c).startswith("C") for c in value):
            raise ValueError("Nickname contains control characters")
        value = value.strip()
        if not 1 <= len(value) <= 100:
            raise ValueError("Nickname must contain 1 to 100 characters")
        return value

    # 只允许 https；同时拒绝反斜杠、空白和控制字符，
    # 再交给 urlsplit 检查主机与端口是否合法。
    @field_validator("avatar_url")
    @classmethod
    def safe_avatar(cls, value):
        if not value:
            return value
        if any(c.isspace() or unicodedata.category(c).startswith("C") for c in value) or "\\" in value:
            raise ValueError("Avatar must be a safe HTTPS URL")
        try:
            url = urlsplit(value)
            if url.scheme != "https" or not url.hostname or url.username is not None or url.password is not None:
                raise ValueError("Avatar must be a safe HTTPS URL")
            url.port
        except ValueError:
            raise ValueError("Avatar must be a safe HTTPS URL") from None
        return value
