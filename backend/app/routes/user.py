"""登录与个人资料路由。

optional_identity 允许匿名访问（无效令牌按游客处理），
required_identity 用于必须登录的接口；两者共用同一套令牌解析逻辑。
"""

from typing import Literal
import ipaddress

from fastapi import APIRouter, Depends, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.errors import AppError
from app.core.identity import Identity, create_token, read_token, require_token_configuration
from app.models.user import DevLoginRequest, LoginRequest, ProfileUpdate

router = APIRouter(prefix="/api/v1/user")
dev_router = APIRouter(prefix="/api/v1/user")
bearer = HTTPBearer(auto_error=False)


async def optional_identity(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    """有令牌就解析，无令牌/无效令牌返回 None（游客）。"""

    return read_token(request.app.state.settings, credentials.credentials) if credentials else None


async def required_identity(identity: Identity | None = Depends(optional_identity)):
    """必须登录的接口依赖；没有有效身份时返回 401。"""

    if identity is None:
        raise AppError(40101, "请重新登录", 401)
    return identity


def success(data):
    """统一成功响应外壳。"""
    return {"code": 0, "message": "ok", "data": data}


async def login_response(request, openid):
    """创建/取回用户并签发令牌。"""

    # 先确认 JWT 配置可用，再创建用户，避免“用户建了但发不出令牌”。
    settings = request.app.state.settings
    require_token_configuration(settings)
    user = await request.app.state.user_repository.upsert_user(openid)
    token = create_token(settings, user["id"], is_test=user["is_test"])
    return success({"token": token, "expires_in": settings.jwt_expire_seconds, "user": user})


@router.post("/login")
async def login(payload: LoginRequest, request: Request):
    """微信登录：用 code 换 openid，再换本站 JWT。"""
    require_token_configuration(request.app.state.settings)
    openid = await request.app.state.identity_provider.exchange(payload.code)
    return await login_response(request, openid)


@dev_router.post("/dev-login")
async def dev_login(payload: DevLoginRequest, request: Request):
    """本地开发登录；同时要求开关打开、development 环境且请求来自回环地址。"""

    settings = request.app.state.settings
    try:
        # 只允许本机访问测试登录；IPv6/IPv4 由 ipaddress 统一判断。
        loopback = request.client is not None and ipaddress.ip_address(request.client.host).is_loopback
    except ValueError:
        loopback = False
    if not settings.dev_login_enabled or settings.app_env != "development" or not loopback:
        raise AppError(40400, "接口不存在", 404)
    return await login_response(request, "dev:" + payload.account)


@router.get("/profile")
async def profile(request: Request, identity: Identity = Depends(required_identity)):
    """读取当前用户资料；生产环境拒绝测试账号令牌。"""
    user = await request.app.state.user_repository.get_profile(identity.user_id)
    if request.app.state.settings.app_env == "production" and user["is_test"]:
        raise AppError(40101, "请重新登录", 401)
    return success(user)


@router.put("/profile")
async def update_profile(payload: ProfileUpdate, request: Request, identity: Identity = Depends(required_identity)):
    """更新昵称/头像。"""
    return success(await request.app.state.user_repository.update_profile(identity.user_id, payload.nickname, payload.avatar_url))


@router.get("/quizzes")
async def quizzes(request: Request, identity: Identity = Depends(required_identity), page: int = Query(1, ge=1),
                  page_size: int = Query(10, ge=1, le=50), search: str = Query("", max_length=100),
                  status: Literal["all", "pending", "completed"] = "all"):
    """分页查询当前用户的题库，支持标题搜索和状态筛选。"""

    return success(await request.app.state.user_repository.list_quizzes(identity.user_id, page, page_size, search.strip(), status))


@router.get("/quizzes/{quiz_id}")
async def quiz_detail(quiz_id: str, request: Request, identity: Identity = Depends(required_identity)):
    """读取题库详情（含作答记录和报告）。"""
    return success(await request.app.state.user_repository.get_quiz(identity.user_id, quiz_id))
