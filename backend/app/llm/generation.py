"""可靠生成器：结构化输出 + 校验 + 有限重试。

所有 AI 调用都从这里走，统一处理：把 JSON Schema 注入提示词、
给每次尝试分配时间预算、失败后追加“只输出合法 JSON”的提醒、
执行业务校验和敏感词检查，最后把上游错误翻译成业务错误码。
"""

import asyncio
import json
import logging
from typing import Callable, Protocol, TypeVar
from langchain_core.messages import BaseMessage, SystemMessage
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, ValidationError
from app.core.config import Settings
from app.core.content import ContentGuard
from app.core.errors import AppError
from app.llm.provider import ProviderFailure

Model = TypeVar("Model", bound=BaseModel)
logger = logging.getLogger(__name__)
# 只记录这些“结构类”错误类型，避免把用户正文写进日志；
# 其他校验错误统一记成 validation_error。
SAFE_SCHEMA_ERROR_TYPES = frozenset({
    "missing", "extra_forbidden", "string_type", "string_too_short", "string_too_long",
    "literal_error", "value_error", "too_short", "too_long", "greater_than_equal", "less_than_equal",
    "finite_number", "int_type", "float_type", "bool_type", "list_type", "model_type", "dict_type",
})


# 依赖倒置：测试可以注入假的 Provider，不需要真的调用 DeepSeek。
class Provider(Protocol):
    """模型提供方的最小接口，只要能把消息转换成指定 schema 的对象。"""

    async def complete(self, schema: type[Model], messages: list[BaseMessage]) -> Model: ...


class ReliableGenerator:
    """带超时、重试、业务校验和内容检查的生成器。"""

    def __init__(self, provider: Provider, settings: Settings, guard: ContentGuard):
        self.provider, self.settings, self.guard = provider, settings, guard

    async def generate(self, schema: type[Model], prompt: ChatPromptTemplate,
                       variables: dict, validate: Callable[[Model], None] | None = None) -> Model:
        """生成并校验一个结构化对象。

        参数:
            schema: 期望的 Pydantic 模型，同时用于生成 JSON Schema 提示。
            prompt: 提示词模板，会注入 schema 与 variables。
            validate: 额外的业务校验，抛异常即视为本次尝试失败。
        """
        messages = prompt.format_messages(schema=json.dumps(schema.model_json_schema(), ensure_ascii=False), **variables)
        # 总超时被平均分给每次尝试，避免第一次卡死把重试机会全部耗尽。
        attempts = self.settings.generation_retries + 1
        attempt_timeout = self.settings.generation_timeout_seconds / attempts
        try:
            async with asyncio.timeout(self.settings.generation_timeout_seconds):
                for attempt in range(attempts):
                    try:
                        # 重试时追加一条系统消息，针对性纠正最常见的失败：Markdown 包裹、字段缺失、截断。
                        attempt_messages = messages if attempt == 0 else [*messages, SystemMessage(content=(
                            "重试要求：只输出一个完整且合法的 JSON 对象，严格遵守既定 schema、题目数量、题型和难度。"
                            "不要 Markdown、额外解释或额外字段，不要遗漏结束括号；内容保持简短准确。"))]
                        async with asyncio.timeout(attempt_timeout):
                            raw = await self.provider.complete(schema, attempt_messages)
                        # 兼容“原始 JSON 字符串”和“已经解析好的对象”两种 Provider 实现。
                        result = schema.model_validate_json(raw) if isinstance(raw, str) else schema.model_validate(raw)
                        if validate is not None:
                            validate(result)
                        # 模型输出也要过敏感词检查，不能只检查用户输入。
                        self.guard.check(result.model_dump())
                        return result
                    # 上游不可重试（如鉴权失败）时立即结束；缺配置给出可操作的提示。
                    except ProviderFailure as exc:
                        logger.warning("generation upstream failure; retryable=%s attempt=%d", exc.retryable, attempt + 1)
                        if not exc.retryable:
                            if exc.missing_config:
                                raise AppError(50301, "请在后端 .env 中配置 DEEPSEEK_API_KEY 后重启服务", 503) from None
                            raise AppError(50301, "AI 服务配置暂不可用，请联系服务维护者", 503) from None
                    # schema 不符、业务校验失败、单次超时都视为本次尝试失败，继续下一次。
                    # 只有最后一次仍超时才返回 504，否则统一返回“生成未成功”。
                    except (ValidationError, ValueError, TimeoutError) as exc:
                        logger.warning("generation invalid or timed out; category=%s attempt=%d", type(exc).__name__, attempt + 1)
                        if isinstance(exc, ValidationError):
                            error_types = sorted({error["type"] if error["type"] in SAFE_SCHEMA_ERROR_TYPES else "validation_error"
                                                  for error in exc.errors(include_input=False, include_context=False)})
                            logger.warning("generation schema_error_types=%s", error_types)
                        if isinstance(exc, TimeoutError) and attempt == attempts - 1:
                            raise AppError(50401, "AI 生成超时，请重试", 504) from None
                raise AppError(50302, "AI 生成暂未成功，请重试", 503)
        except TimeoutError:
            raise AppError(50401, "AI 生成超时，请重试", 504) from None
