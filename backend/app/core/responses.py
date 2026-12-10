"""统一的失败响应格式。

所有接口成功时返回 {code: 0, message: "ok", data: ...}，
失败时也保持同一外层结构，只是 code 非 0 且 data 为 null，
方便前端用一份解析逻辑处理成功与失败。
"""
from starlette.responses import JSONResponse


def error_response(code: int, message: str, status_code: int) -> JSONResponse:
    """构造一个业务错误 JSON 响应。

    参数:
        code: 业务错误码（例如 42201、50304），前端据此区分错误类型。
        message: 可直接展示给用户的中文提示。
        status_code: HTTP 状态码，用于让网关/客户端识别传输层结果。
    """
    return JSONResponse(status_code=status_code, content={"code": code, "message": message, "data": None})
