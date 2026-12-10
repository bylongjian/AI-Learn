"""本地内容兜底筛查。

在调用模型前后各检查一次用户输入与模型输出，
命中配置的敏感词就拒绝。它只是廉价的最后一道闸门，
不能替代真正的内容审核服务。
"""

import json
from app.core.errors import AppError


# casefold 比 lower 更适合做不区分大小写的匹配。
class ContentGuard:
    """可配置的本地敏感词筛查；不是完整的内容审核服务。"""

    # 结构化内容先序列化再检查，避免只查用户输入而漏掉模型生成的字段。

    def __init__(self, blocked_terms: list[str]):
        self.blocked_terms = [term.casefold() for term in blocked_terms if term.strip()]

    def check(self, content) -> None:
        """检查字符串或可序列化对象；命中敏感词时抛出 42202。"""

        text = (content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)).casefold()
        if any(term in text for term in self.blocked_terms):
            raise AppError(42202, "内容暂不支持，请调整学习主题后重试", 422)
