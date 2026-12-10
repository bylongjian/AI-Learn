"""业务异常定义。

路由和 service 只负责抛出带业务码的异常，
main.py 注册的异常处理器统一把它们转换成 {code, message, data} 响应，
这样前端不需要解析多种错误格式。
"""

class AppError(Exception):
    """可预期的业务错误：code 给前端判断，message 可直接展示，status_code 走 HTTP 层。"""

    def __init__(self, code: int, message: str, status_code: int = 503):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code



# 主题有歧义时不是失败，而是让用户先选领域；沿用 409 表示需要用户补充决策。
class TopicClarification(AppError):
    """需要用户确认学习领域的特殊错误，data.options 会原样返回给前端。"""

    def __init__(self, options):
        super().__init__(40902, "这个主题有多个含义，请选择你想学习的领域", 409)
        # 只暴露展示需要的字段，不把来源 id 等内部信息带到前端。
        self.options = [{"label": option.label, "description": option.description} for option in options]
