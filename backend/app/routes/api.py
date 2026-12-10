"""核心业务路由：健康检查、出题、报告。

登录是可选的：带有效令牌时把题库/报告保存到账号，
没有令牌时按游客处理，只把结果返回给前端本地保存。
"""

import asyncio
from fastapi import APIRouter, Depends, Request, Response
from app.core.errors import AppError
from app.core.identity import Identity
from app.routes.user import optional_identity
from app.storage import canonical_records, selections
from app.models.quiz import QuizRequest
from app.models.report import ReportRequest

router = APIRouter(prefix="/api/v1")


@router.get("/health")
async def health():
    """健康检查；不依赖数据库/模型，未配置任何 Key 时也应返回 ok。"""
    return {"code": 0, "message": "ok", "data": {"status": "ok"}}


@router.post("/quiz/generate")
async def generate_quiz(payload: QuizRequest, request: Request, response: Response, identity: Identity | None = Depends(optional_identity)):
    """生成题库；整个请求有总超时，避免资料获取 + 生成无限拖长。"""

    try:
        async with asyncio.timeout(request.app.state.settings.quiz_request_timeout_seconds):
            # 文档出题必须登录：要按 user_id 做归属校验，游客没有可授权访问的文档。
            if payload.doc_id is not None:
                if identity is None:
                    raise AppError(40101,"文档出题需要登录，请重新登录",401)
                document = await request.app.state.documents.repository.get(identity.user_id,payload.doc_id,ready=True)
                quiz = await request.app.state.quiz_service.generate(payload,document=document)
            else:
                quiz = await request.app.state.quiz_service.generate(payload)
            if identity is not None:
                # 已登录才落库；X-Learning-User 让前端确认内容确实存进了当前账号。
                await request.app.state.user_repository.save_quiz(identity.user_id, quiz)
                response.headers["X-Learning-User"] = identity.user_id
            return {"code": 0, "message": "ok", "data": quiz.model_dump()}
    except TimeoutError:
        raise AppError(50401, "题库生成请求超时，请重试", 504) from None


@router.post("/report/generate")
async def generate_report(payload: ReportRequest, request: Request, response: Response, identity: Identity | None = Depends(optional_identity)):
    """生成报告；登录用户走幂等保存，游客只返回即时结果。"""

    if identity is not None:
        key = (identity.user_id, payload.quiz_id)
        locks = request.app.state.report_locks
        # 同一用户 + 同一题库串行处理，避免两次点击同时生成/写库；
        # 跨进程仍由 MySQL 行锁和查询条件兜底。
        lock = locks.setdefault(key, asyncio.Lock())
        async with lock:
            detail = await request.app.state.user_repository.get_quiz(identity.user_id, payload.quiz_id)
            # 以服务端保存的题目为准，防止客户端篡改题目/答案后重新生成报告。
            if [q.model_dump() for q in payload.questions] != detail["quiz"]["questions"]:
                raise AppError(42202, "题目与已保存的练习不一致，请重新打开练习", 422)
            canonical = ReportRequest(**{**payload.model_dump(), "questions": detail["quiz"]["questions"], "topic": detail["quiz"]["title"]})
            # 已有报告时只做幂等校验：选项一致返回旧报告，不一致提示已提交。
            if detail["report"] is not None:
                if selections(detail["answer_records"]) != selections(canonical_records(canonical)):
                    raise AppError(40901, "该练习已提交，请查看已保存的报告", 409)
                result = detail["report"]
            else:
                report = await request.app.state.report_service.generate(canonical)
                result = await request.app.state.user_repository.save_result(identity.user_id, canonical, report)
            response.headers["X-Learning-User"] = identity.user_id
            return {"code": 0, "message": "ok", "data": result}
    report = await request.app.state.report_service.generate(payload)
    return {"code": 0, "message": "ok", "data": report.model_dump()}
